import {setupProfiler} from './hx60.mjs';
const $ = (s) => document.querySelector(s);

// Jeton d'installation (injecté dans l'URL au chargement par MainActivity, mémorisé localement).
const HEXORA_TOKEN = (() => {
  try {
    const fromHash = new URLSearchParams(location.hash.replace(/^#/, '')).get('token');
    const fromUrl = new URLSearchParams(location.search).get('token');
    const token = fromHash || fromUrl;
    if (token) {
      localStorage.setItem('hexora.token', token);
      // Retire le jeton de l'URL (hash/query) après lecture.
      history.replaceState(null, '', location.pathname + location.search);
      return token;
    }
    return localStorage.getItem('hexora.token') || '';
  } catch { return ''; }
})();
function authHeaders(extra = {}) {
  const h = { ...extra };
  if (HEXORA_TOKEN) h.Authorization = `Bearer ${HEXORA_TOKEN}`;
  return h;
}
function authUrl(url) {
  if (!HEXORA_TOKEN) return url;
  return url + (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(HEXORA_TOKEN);
}

const state = {
  sessions: [],
  sessionId: null,
  session: null,
  provider: localStorage.getItem('hexora.provider') || 'qwen4',
  providers: {},
  streaming: false,
  pending: null,
  view: 'chat',
  abort: null,
  tts: localStorage.getItem('hexora.tts') === '1',
  attachment: null,
  mode: ['LOCAL', 'INTERNET', 'AUTO'].includes(localStorage.getItem('hexora.mode')) ? localStorage.getItem('hexora.mode') : 'LOCAL',
};

// ---------- utilitaires ----------
function escapeHtml(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** Texte d'un message : chaine, ou liste {text, image_url} quand une image est jointe. */
function messageText(content) {
  if (Array.isArray(content)) return content.filter((c) => c && c.type === 'text').map((c) => c.text || '').join('\n');
  return String(content ?? '');
}

function mdToHtml(src) {
  const blocks = [];
  let text = escapeHtml(src).replace(/```(\w*)\n?([\s\S]*?)```/g, (_m, _lang, code) => {
    blocks.push(`<pre><code>${code.replace(/\n$/, '')}</code></pre>`);
    return `\u0000${blocks.length - 1}\u0000`;
  });
  text = text.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  text = text.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  text = text.replace(/(^|\W)\*([^*\n]+)\*/g, '$1<em>$2</em>');
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  const lines = text.split('\n');
  let html = '';
  let inList = false;
  for (const line of lines) {
    const h = line.match(/^(#{1,3})\s+(.*)$/);
    const li = line.match(/^\s*[-*]\s+(.*)$/);
    if (li) {
      if (!inList) { html += '<ul>'; inList = true; }
      html += `<li>${li[1]}</li>`;
      continue;
    }
    if (inList) { html += '</ul>'; inList = false; }
    if (h) { html += `<h${h[1].length}>${h[2]}</h${h[1].length}>`; continue; }
    if (!line.trim()) continue;
    html += `<p>${line}</p>`;
  }
  if (inList) html += '</ul>';
  return html.replace(/\u0000(\d+)\u0000/g, (_m, i) => blocks[Number(i)]);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: authHeaders({ 'Content-Type': 'application/json', ...(opts.headers || {}) }),
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try { msg += ` : ${(await res.json()).error}`; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

// ---------- SSE ----------
async function streamPost(path, body, onEvent, signal) {
  const res = await fetch(path, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    const t = await res.text().catch(() => '');
    throw new Error(`HTTP ${res.status} ${t.slice(0, 200)}`);
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split('\n')) {
        if (!line.startsWith('data:')) continue;
        const payload = line.slice(5).trim();
        if (!payload || payload === '[DONE]') continue;
        try { onEvent(JSON.parse(payload)); } catch {}
      }
    }
  }
}

// ---------- rendu chat ----------
const messagesEl = $('#messages');
let live = null; // {turn, textEl, bubbleEl, toolsEl, text, cards:Map}

function scrollBottom() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function hideEmpty() {
  const empty = $('#empty-state');
  if (empty) empty.remove();
}

function addUserBubble(text, index = null, isLast = false, hasImage = false) {
  const el = document.createElement('div');
  el.className = 'msg user';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  const txt = document.createElement('div');
  txt.innerHTML = escapeHtml(hasImage ? `${text}\n🖼 image jointe` : text).replace(/\n/g, '<br>');
  bubble.appendChild(txt);
  if (index != null) {
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const editBtn = document.createElement('button');
    editBtn.textContent = 'Modifier';
    editBtn.onclick = () => startEdit(el, index, text);
    actions.appendChild(editBtn);
    if (isLast) {
      const retry = document.createElement('button');
      retry.textContent = 'Régénérer';
      retry.onclick = () => regenerate();
      actions.appendChild(retry);
    }
    bubble.appendChild(actions);
  }
  el.appendChild(bubble);
  messagesEl.appendChild(el);
  scrollBottom();
}

function renderMetrics(node, m = {}) {
  const fmt = (v, digits) => v != null && Number.isFinite(Number(v)) && Number(v) >= 0
    ? Number(v).toLocaleString('fr-FR', { maximumFractionDigits: digits }) : '—';
  const parts = [
    'Décodage natif ' + fmt(m.decode_tps, 2) + ' tok/s',
    'Préfill ' + fmt(m.prefill_tps, 2) + ' tok/s',
    'TTFT ' + fmt(m.ttft_ms, 0) + ' ms',
  ];
  if (m.generated != null) parts.push(m.generated+' tokens moteur');
  if (m.request_tps != null) parts.push('Requête modèle '+fmt(m.request_tps,2)+' tok/s');
  if (m.draft != null) parts.push('DFlash '+fmt(m.accepted,0)+'/'+m.draft+' acceptés');
  if (m.rollback != null) parts.push(fmt(m.rollback,0)+' lignes rejouées ou annulées');
  if (m.decode_tps == null && m.prefill_tps == null && m.ttft_ms == null && parts.length===3) return null;
  const d = document.createElement('div');
  d.className = 'msg-metrics muted';
  d.textContent = parts.join(' · ');
  return d;
}

function addAssistantBubble(text, { streaming = false, canRegenerate = false, metrics = null } = {}) {
  const el = document.createElement('div');
  el.className = 'msg assistant';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  const role = document.createElement('div');
  role.className = 'role';
  role.textContent = 'HEXORA';
  const md = document.createElement('div');
  md.className = 'md';
  md.innerHTML = mdToHtml(text);
  bubble.appendChild(role);
  bubble.appendChild(md);
  if (metrics) {
    const mnode = renderMetrics(null, metrics);
    if (mnode) bubble.appendChild(mnode);
  }
  if (streaming) {
    const cur = document.createElement('span');
    cur.className = 'muted';
    cur.textContent = '…';
    bubble.appendChild(cur);
  } else {
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const copy = document.createElement('button');
    copy.textContent = 'Copier';
    copy.onclick = () => navigator.clipboard?.writeText(text).catch(() => {});
    actions.appendChild(copy);
    if (canRegenerate) {
      const regen = document.createElement('button');
      regen.textContent = 'Régénérer';
      regen.onclick = () => regenerate();
      actions.appendChild(regen);
    }
    bubble.appendChild(actions);
  }
  el.appendChild(bubble);
  messagesEl.appendChild(el);
  scrollBottom();
  return el;
}

function addError(text) {
  const el = document.createElement('div');
  el.className = 'error-bubble';
  el.textContent = text;
  messagesEl.appendChild(el);
  scrollBottom();
}

function makeToolCard(toolId, args, status = 'running', result = '', durationMs = null) {
  const card = document.createElement('div');
  card.className = 'tool-card';
  const statusLabel = { running: 'en cours', ok: 'ok', err: 'échec', cancelled: 'annulé' }[status] || status;
  card.innerHTML = `
    <div class="tool-head">
      <span class="tool-id">${escapeHtml(toolId)}</span>
      <span class="tool-status ${status}">${statusLabel}${durationMs != null ? ` · ${durationMs} ms` : ''}</span>
    </div>
    <div class="tool-args"></div>
    <div class="tool-result"></div>`;
  card.querySelector('.tool-args').textContent = JSON.stringify(args || {});
  const resEl = card.querySelector('.tool-result');
  const setResult = (text) => {
    resEl.textContent = text || '';
    const shot = String(text || '').match(/\/files\/screenshots\/([\w.-]+\.png)/);
    if (shot) {
      const img = document.createElement('img');
      img.className = 'shot';
      img.alt = 'Capture ecran';
      img.src = authUrl(`/files/screenshots/${shot[1]}`);
      resEl.appendChild(img);
    }
  };
  setResult(result);
  card._update = (st, text, ms) => {
    const badge = card.querySelector('.tool-status');
    badge.className = `tool-status ${st}`;
    badge.textContent = `${({ running: 'en cours', ok: 'ok', err: 'échec', cancelled: 'annulé' }[st] || st)}${ms != null ? ` · ${ms} ms` : ''}`;
    if (text != null) setResult(text);
  };
  return card;
}

function ensureLive() {
  if (live) return live;
  hideEmpty();
  const turn = document.createElement('div');
  turn.className = 'turn';
  turn.innerHTML = `
    <div class="status-line" hidden></div>
    <div class="msg assistant" style="display:none"><div class="bubble"><div class="role">HEXORA</div><div class="md"></div></div></div>
    <div class="live-text"></div>
    <div class="tools-slot"></div>`;
  messagesEl.appendChild(turn);
  live = {
    turn,
    statusEl: turn.querySelector('.status-line'),
    bubbleEl: turn.querySelector('.msg.assistant'),
    textEl: turn.querySelector('.md'),
    toolsEl: turn.querySelector('.tools-slot'),
    text: '',
    cards: new Map(),
  };
  return live;
}

function handleEvent(e) {
  if (e.type === 'session') {
    state.sessionId = e.id;
    $('#session-title').textContent = e.title || '';
    loadSessions().catch(() => {});
    return;
  }
  if (e.type === 'status') {
    const l = ensureLive();
    if (l.statusEl) { l.statusEl.hidden = false; l.statusEl.textContent = e.message || ''; }
    scrollBottom();
    return;
  }
  if (e.type === 'text') {
    const l = ensureLive();
    l.text += e.text;
    l.bubbleEl.style.display = '';
    l.textEl.innerHTML = mdToHtml(l.text);
    scrollBottom();
    return;
  }
  if (e.type === 'tool_start') {
    const l = ensureLive();
    const card = makeToolCard(e.toolId, e.args, 'running');
    l.cards.set(e.id, card);
    l.toolsEl.appendChild(card);
    scrollBottom();
    return;
  }
  if (e.type === 'tool_end') {
    const l = ensureLive();
    const card = l.cards.get(e.id) || makeToolCard(e.toolId || 'outil', {}, 'running');
    if (!l.cards.has(e.id)) l.toolsEl.appendChild(card);
    card._update(e.ok ? 'ok' : (e.cancelled ? 'cancelled' : 'err'), e.text || '', e.durationMs);
    l.cards.set(e.id, card);
    scrollBottom();
    return;
  }
  if (e.type === 'confirmation') {
    state.pending = e;
    renderConfirm();
    return;
  }
  if (e.type === 'done') {
    if (state.pending) { state.pending = null; renderConfirm(); }
    if (live && live.bubbleEl) {
      const old = live.bubbleEl.querySelector('.msg-metrics');
      if (old) old.remove();
      const mnode = renderMetrics(null, e.metrics || {});
      if (mnode) live.bubbleEl.querySelector('.bubble')?.appendChild(mnode);
    }
    live = null;
    if (e.message) speakText(e.message);
    loadSessions().catch(() => {});
    return;
  }
  if (e.type === 'error') {
    addError(e.message || 'Erreur inconnue');
  }
}

function renderConfirm() {
  const slot = $('#confirm-slot');
  slot.innerHTML = '';
  if (!state.pending) return;
  const p = state.pending;
  const card = document.createElement('div');
  card.className = 'confirm-card';
  card.innerHTML = `
    <div class="text">
      <span class="label">Confirmation requise</span>
      <span class="desc">${escapeHtml(p.description || p.toolId)}</span>
    </div>
    <div class="actions">
      <button class="btn primary" data-act="yes">Confirmer</button>
      <button class="btn ghost" data-act="no">Annuler</button>
    </div>`;
  card.querySelector('[data-act="yes"]').onclick = () => decide(true);
  card.querySelector('[data-act="no"]').onclick = () => decide(false);
  slot.appendChild(card);
}

async function decide(approve) {
  if (!state.sessionId || state.streaming) return;
  state.pending = null;
  renderConfirm();
  await runStream(`/api/sessions/${state.sessionId}/confirm`, { approve });
}

function updateComposer() {
  $('#send-btn').disabled = state.streaming;
  $('#input').disabled = state.streaming;
  $('#stop-btn').hidden = !state.streaming;
}

function stopStream() {
  if (!state.abort) return;
  state.abort.abort();
}

async function refreshSession() {
  if (!state.sessionId) return;
  try {
    const s = await api(`/api/sessions/${state.sessionId}`);
    state.session = s;
    if (state.view === 'chat') renderSessionMessages(s);
  } catch {}
}

async function runStream(path, body) {
  const ac = new AbortController();
  state.abort = ac;
  state.streaming = true;
  updateComposer();
  live = null;
  let aborted = false;
  try {
    await streamPost(path, body, handleEvent, ac.signal);
  } catch (err) {
    if (err?.name === 'AbortError') aborted = true;
    else addError(`Erreur : ${err.message}`);
  } finally {
    state.abort = null;
    state.streaming = false;
    live = null;
    updateComposer();
    if (aborted) addError('Génération arrêtée.');
    await refreshSession();
    loadSessions().catch(() => {});
  }
}

async function regenerate() {
  if (!state.sessionId || state.streaming) return;
  for (let el = messagesEl.lastElementChild; el; ) {
    const prev = el.previousElementSibling;
    if (el.classList.contains('msg') && el.classList.contains('user')) break;
    el.remove();
    el = prev;
  }
  await runStream(`/api/sessions/${state.sessionId}/regenerate`, {});
}

function startEdit(el, index, oldText) {
  if (state.streaming || !state.sessionId) return;
  const bubble = el.querySelector('.bubble');
  bubble.innerHTML = '';
  const box = document.createElement('div');
  box.className = 'edit-box';
  const ta = document.createElement('textarea');
  ta.value = oldText;
  const row = document.createElement('div');
  row.className = 'row';
  const cancel = document.createElement('button');
  cancel.className = 'btn ghost';
  cancel.textContent = 'Annuler';
  cancel.onclick = () => renderSessionMessages(state.session);
  const save = document.createElement('button');
  save.className = 'btn primary';
  save.textContent = 'Enregistrer & renvoyer';
  save.onclick = async () => {
    const val = ta.value.trim();
    if (!val) return;
    for (let n = el; n; ) {
      const next = n.nextElementSibling;
      n.remove();
      n = next;
    }
    await runStream(`/api/sessions/${state.sessionId}/edit`, { index, text: val });
  };
  row.append(cancel, save);
  box.append(ta, row);
  bubble.append(box);
  ta.focus();
}

async function ensureSession() {
  if (state.sessionId) return state.sessionId;
  const created = await api('/api/sessions', { method: 'POST', body: JSON.stringify({ provider: state.provider }) });
  state.sessionId = created.id;
  state.session = created;
  return created.id;
}

function updateModeBtn() {
  const b = $('#mode-btn');
  if (!b) return;
  const labels = { LOCAL: '🔒 LOCAL', INTERNET: '🌐 INTERNET', AUTO: '⚡ AUTO' };
  b.textContent = labels[state.mode] || state.mode;
  b.classList.toggle('mode-on', state.mode !== 'LOCAL');
}
function cycleMode() {
  const order = ['LOCAL', 'INTERNET', 'AUTO'];
  state.mode = order[(order.indexOf(state.mode) + 1) % order.length];
  localStorage.setItem('hexora.mode', state.mode);
  updateModeBtn();
}

function renderAttachmentChip() {
  const el = $('#attachment-chip');
  if (!el) return;
  if (!state.attachment) {
    el.hidden = true;
    el.innerHTML = '';
    return;
  }
  const att = state.attachment;
  const info = att.kind === 'image' ? `🖼 ${escapeHtml(att.name)} (image)` : `📎 ${escapeHtml(att.name)} (${att.text.length} car.)`;
  el.hidden = false;
  el.innerHTML = `<span>${info}</span><button type="button" title="Retirer">✕</button>`;
  el.querySelector('button').onclick = () => { state.attachment = null; renderAttachmentChip(); };
}

async function sendMessage(text) {
  const raw = String(text || '').trim();
  const att = state.attachment;
  if ((!raw && !att) || state.streaming) return;
  if (state.pending) {
    await decide(/^(confirmer|oui|ok)$/i.test(raw));
    return;
  }
  const clean = raw || (att && att.kind === 'image' ? 'Décris cette image.' : 'Analyse la pièce jointe.');
  const body = { text: clean, provider: state.provider, mode: state.mode };
  let shown = clean;
  if (att) {
    if (att.kind === 'image') {
      body.image = att.image;
      shown = `${clean}\n🖼 ${att.name}`;
    } else {
      body.text = `${clean}\n\n[Pièce jointe : ${att.name}]\n${att.text}`;
      shown = `${clean}\n📎 ${att.name}`;
    }
    state.attachment = null;
    renderAttachmentChip();
  }
  hideEmpty();
  addUserBubble(shown);
  let id;
  try {
    id = await ensureSession();
  } catch (e) {
    addError(`Message non envoyé : ${e.message}`);
    return;
  }
  await runStream(`/api/sessions/${id}/messages`, body);
}

/** Redimensionne une image (max 768 px, JPEG 0.85) comme l'assistant hybride OP15, pour image_url. */
function fileToResizedDataUrl(file, maxDim = 768, quality = 0.85) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      try {
        const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
        const w = Math.max(1, Math.round(img.naturalWidth * scale));
        const h = Math.max(1, Math.round(img.naturalHeight * scale));
        const canvas = document.createElement('canvas');
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, w, h);
        URL.revokeObjectURL(url);
        resolve(canvas.toDataURL('image/jpeg', quality));
      } catch (e) {
        URL.revokeObjectURL(url);
        reject(e);
      }
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('image illisible')); };
    img.src = url;
  });
}

// ---------- historique ----------
function renderSessionMessages(session) {
  messagesEl.innerHTML = '';
  live = null;
  state.pending = null;
  const callInfo = new Map();
  for (const m of session.messages || []) {
    if (m.role === 'assistant' && m.tool_calls) {
      for (const tc of m.tool_calls) {
        callInfo.set(tc.id, { toolId: tc.function?.name || 'outil', args: safeParse(tc.function?.arguments) });
      }
    }
  }
  if (!(session.messages || []).some((m) => m.role === 'user' || (m.role === 'assistant' && m.content))) {
    renderEmptyState();
  }
  const list = session.messages || [];
  let lastUser = -1;
  let lastAssistant = -1;
  list.forEach((m, i) => {
    if (m.role === 'user') lastUser = i;
    if (m.role === 'assistant' && m.content) lastAssistant = i;
  });
  list.forEach((m, i) => {
    if (m.role === 'user') addUserBubble(messageText(m.content), i, i === lastUser, Array.isArray(m.content) && m.content.some((c) => c?.type === 'image_url'));
    else if (m.role === 'assistant' && m.content) addAssistantBubble(m.content, { canRegenerate: i === lastAssistant && !session.pending, metrics: m.metrics || null });
    else if (m.role === 'tool') {
      const info = callInfo.get(m.tool_call_id) || { toolId: 'outil', args: {} };
      const err = String(m.content || '').startsWith('ERREUR');
      messagesEl.appendChild(makeToolCard(info.toolId, info.args, err ? 'err' : 'ok', m.content || ''));
    }
  });
  if (session.pending) {
    state.pending = {
      toolId: session.pending.call?.toolId,
      description: session.pending.description,
      args: session.pending.call?.args,
    };
  }
  renderConfirm();
}

function safeParse(s) {
  try { return JSON.parse(s || '{}'); } catch { return {}; }
}

function renderEmptyState() {
  messagesEl.innerHTML = `
    <div class="empty-state" id="empty-state">
      <div class="empty-orb"></div>
      <h1>Que puis-je faire pour toi ?</h1>
      <p>L'agent lit l'écran Android, tape, saisit du texte, lance des apps et mémorise tes préférences. Les actions sensibles demandent ta confirmation.</p>
      <div class="suggestions">
        <button class="suggestion" data-text="Lis l'écran actuel et décris ce qui est affiché.">Lis l'écran actuel</button>
        <button class="suggestion" data-text="Retiens que je préfère les réponses courtes en français.">Retiens une préférence</button>
        <button class="suggestion" data-text="Ouvre l'application Paramètres.">Ouvre les Paramètres</button>
      </div>
    </div>`;
  bindSuggestions();
}

function bindSuggestions() {
  messagesEl.querySelectorAll('.suggestion').forEach((b) => {
    b.onclick = () => sendMessage(b.dataset.text);
  });
}

async function loadSessions() {
  state.sessions = await api('/api/sessions');
  const list = $('#session-list');
  list.innerHTML = '';
  for (const s of state.sessions) {
    const item = document.createElement('div');
    item.className = `session-item${s.id === state.sessionId ? ' active' : ''}`;
    item.innerHTML = `
      <span class="name">${escapeHtml(s.title || 'Conversation')}</span>
      ${s.pending ? '<span class="badge">à confirmer</span>' : ''}
      <button class="del" title="Supprimer">✕</button>`;
    item.onclick = () => openSession(s.id);
    item.querySelector('.del').onclick = async (ev) => {
      ev.stopPropagation();
      await api(`/api/sessions/${s.id}`, { method: 'DELETE' });
      if (state.sessionId === s.id) newChat();
      await loadSessions();
    };
    list.appendChild(item);
  }
}

async function openSession(id) {
  if (state.streaming) return;
  const session = await api(`/api/sessions/${id}`);
  state.sessionId = session.id;
  state.session = session;
  if (session.provider && state.providers[session.provider]) {
    state.provider = session.provider;
    $('#provider-select').value = session.provider;
    localStorage.setItem('hexora.provider', session.provider);
  }
  $('#session-title').textContent = session.title || '';
  switchView('chat');
  renderSessionMessages(session);
  loadSessions().catch(() => {});
}

function newChat() {
  if (state.streaming) return;
  state.sessionId = null;
  state.session = null;
  state.pending = null;
  renderConfirm();
  $('#session-title').textContent = '';
  renderEmptyState();
  switchView('chat');
  loadSessions().catch(() => {});
}

// ---------- vues ----------
function closeDrawer() {
  $('#drawer').classList.remove('open');
  $('#drawer').setAttribute('aria-hidden', 'true');
}
function openDrawer() {
  $('#drawer').classList.add('open');
  $('#drawer').setAttribute('aria-hidden', 'false');
}

function switchView(view) {
  state.view = view;
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.dataset.view === view));
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
  $('#view-title').textContent = { performance: 'Performances', chat: 'NEXUS', op15: 'OP15', notes: 'Notes', photo: 'Photo & retouche', tools: 'Outils', memory: 'Mémoire', automations: 'Automatisations', engines: 'Moteurs & IA', screen: 'Écran du téléphone' }[view] || view;
  if (view === 'screen') startMirror(); else stopMirror();
  if (view === 'op15') startOp15(); else stopOp15();
  if (view === 'notes') loadNotes().catch((e) => alert(e.message));
  if (view === 'tools') loadTools().catch((e) => alert(e.message));
  if (view === 'memory') { loadMemory().catch((e) => alert(e.message)); loadAppCards().catch((e) => alert(e.message)); }
  if (view === 'automations') loadAutomations().catch((e) => alert(e.message));
  if (view === 'engines') {
    loadEngines().catch((e) => alert(e.message));
    loadModelsView().catch((e) => alert(e.message));
    loadGmailStatus().catch(() => {});
    loadMcpServers().catch(() => {});
  } else {
    stopModelPolling();
  }
}

// ---------- Notes locales ----------
async function loadNotes() {
  const notes = await api('/api/notes');
  const list = $('#notes-list');
  if (!list) return;
  list.innerHTML = '';
  if (!notes.length) list.innerHTML = '<div class="muted">Aucune note. Ajoute-en une ou demande à l\'agent « prends une note … ».</div>';
  for (const n of notes) {
    const card = document.createElement('div');
    card.className = 'card';
    card.innerHTML = `
      <div class="grow">
        <div class="summary">${escapeHtml(n.text)}</div>
        <div class="meta">${new Date(n.createdAt).toLocaleString('fr-FR')} · #${escapeHtml(n.id)}</div>
      </div>
      <button class="btn ghost sm" title="Supprimer">✕</button>`;
    card.querySelector('button').onclick = async () => {
      await api(`/api/notes/${encodeURIComponent(n.id)}`, { method: 'DELETE' });
      loadNotes().catch(() => {});
    };
    list.appendChild(card);
  }
}

// ---------- Photo & retouche (canvas, sans dependance) ----------
let photoImg = null;
let photoRot = 0;
let photoFlip = false;

function loadImageEl(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('image illisible'));
    img.src = src;
  });
}

function readFileDataUrl(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(new Error('lecture du fichier impossible'));
    r.readAsDataURL(file);
  });
}

function photoFilterString() {
  const b = Number($('#photo-bright')?.value || 0);
  const c = Number($('#photo-contrast')?.value || 0);
  const s = Number($('#photo-sat')?.value ?? 100);
  const g = $('#photo-gray')?.checked ? 100 : 0;
  return `brightness(${100 + b}%) contrast(${100 + c}%) saturate(${s}%) grayscale(${g}%)`;
}

function renderPhoto() {
  if (!photoImg) return;
  const canvas = $('#photo-canvas');
  if (!canvas) return;
  const swap = photoRot % 2 === 1;
  const w = photoImg.naturalWidth, h = photoImg.naturalHeight;
  const cw = swap ? h : w, ch = swap ? w : h;
  canvas.width = cw;
  canvas.height = ch;
  const ctx = canvas.getContext('2d');
  ctx.save();
  ctx.filter = photoFilterString();
  ctx.translate(cw / 2, ch / 2);
  ctx.rotate((photoRot * Math.PI) / 2);
  if (photoFlip) ctx.scale(-1, 1);
  ctx.drawImage(photoImg, -w / 2, -h / 2);
  ctx.restore();
}

function syncPhotoLabels() {
  const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
  set('#photo-bright-val', $('#photo-bright')?.value || '0');
  set('#photo-contrast-val', $('#photo-contrast')?.value || '0');
  set('#photo-sat-val', $('#photo-sat')?.value || '100');
}

async function preparePhoto(file) {
  const raw = await readFileDataUrl(file);
  let img = await loadImageEl(raw);
  const maxDim = 1024;
  if (Math.max(img.naturalWidth, img.naturalHeight) > maxDim) {
    const scale = maxDim / Math.max(img.naturalWidth, img.naturalHeight);
    const c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(img.naturalWidth * scale));
    c.height = Math.max(1, Math.round(img.naturalHeight * scale));
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    img = await loadImageEl(c.toDataURL('image/jpeg', 0.92));
  }
  photoImg = img;
  photoRot = 0;
  photoFlip = false;
  $('#photo-bright').value = '0';
  $('#photo-contrast').value = '0';
  $('#photo-sat').value = '100';
  $('#photo-gray').checked = false;
  syncPhotoLabels();
  $('#photo-canvas').hidden = false;
  $('#photo-empty').hidden = true;
  $('#photo-controls').hidden = false;
  $('#photo-actions').hidden = false;
  $('#photo-rotate').hidden = false;
  $('#photo-flip').hidden = false;
  $('#photo-status').textContent = `Image ${img.naturalWidth}×${img.naturalHeight} px chargée — ${file.name}`;
  renderPhoto();
}

function photoDataUrl() {
  const canvas = $('#photo-canvas');
  return canvas ? canvas.toDataURL('image/jpeg', 0.92) : null;
}

// ---------- Gmail OAuth (UI) ----------
async function loadGmailStatus() {
  const st = await api('/api/gmail/status');
  const pill = $('#gmail-pill');
  if (pill) {
    pill.textContent = st.connected ? `connecté${st.email ? ` · ${st.email}` : ''}` : (st.configured ? 'configuré, non connecté' : 'non configuré');
    pill.className = `pill ${st.connected ? 'ok' : st.configured ? '' : 'err'}`;
  }
  const cid = $('#gmail-client-id');
  if (cid && document.activeElement !== cid) cid.value = cid.value || '';
  const ruri = $('#gmail-redirect-uri');
  if (ruri && document.activeElement !== ruri) ruri.value = st.redirectUri || '';
  const msg = $('#gmail-status');
  if (msg) msg.textContent = `Redirect URI à autoriser dans Google Cloud : ${st.redirectUri}`;
}

async function saveGmailConfig() {
  const body = {
    clientId: $('#gmail-client-id').value.trim(),
    clientSecret: $('#gmail-client-secret').value.trim(),
    redirectUri: $('#gmail-redirect-uri').value.trim(),
  };
  if (!body.clientId) { alert('Client ID requis'); return; }
  await api('/api/gmail/config', { method: 'POST', body: JSON.stringify(body) });
  $('#gmail-client-secret').value = '';
  await loadGmailStatus();
  const msg = $('#gmail-status');
  if (msg) msg.textContent = 'Réglages Gmail enregistrés. Clique sur Connecter Gmail.';
}

async function connectGmail() {
  try {
    const st = await api('/api/gmail/status');
    if (!st.configured) { alert('Renseigne le Client ID et le Client Secret puis Enregistrer.'); return; }
    const { url } = await api('/api/gmail/auth?json=1');
    window.open(url, '_blank', 'noopener');
  } catch (e) { alert(e.message); }
}

async function loadMcpServers() {
  const servers = await api('/api/mcp/servers');
  const list = $('#mcp-list');
  if (!list) return;
  list.innerHTML = '';
  if (!servers.length) list.innerHTML = '<div class="muted">Aucun serveur MCP sortant configuré.</div>';
  for (const s of servers) {
    const card = document.createElement('div');
    card.className = 'card';
    card.innerHTML = `
      <div class="grow">
        <div class="title">${escapeHtml(s.name)} <span class="muted">${escapeHtml(s.url)}</span></div>
        <div class="meta${s.error ? ' err' : ' ok'}">${s.tools.length} outil(s)${s.error ? ` · erreur : ${escapeHtml(s.error)}` : ' · connecté'}</div>
      </div>
      <button class="btn ghost sm">✕</button>`;
    card.querySelector('button').onclick = async () => {
      await api(`/api/mcp/servers/${encodeURIComponent(s.id)}`, { method: 'DELETE' });
      loadMcpServers().catch(() => {});
    };
    list.appendChild(card);
  }
}

// ---------- OP15 : tableau de bord materiel + terminal ----------
let op15Timer = null;
let op15Busy = false;

function stopOp15() {
  if (op15Timer) {
    clearInterval(op15Timer);
    op15Timer = null;
  }
  op15Busy = false;
}

function startOp15() {
  stopOp15();
  loadOp15();
  op15Timer = setInterval(() => {
    if (state.view === 'op15' && !document.hidden) loadOp15();
  }, 8000);
}

async function loadOp15() {
  if (op15Busy) return;
  op15Busy = true;
  try {
    const res = await fetch(authUrl('/api/op15/status'));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    renderOp15(data);
    const err = $('#op15-error');
    if (err) err.hidden = true;
  } catch (e) {
    const err = $('#op15-error');
    if (err) { err.hidden = false; err.textContent = e.message; }
  } finally {
    op15Busy = false;
  }
}

function fmtGb(kb) { return (Number(kb || 0) / 1048576).toFixed(1); }
function fmtUptime(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return `${d ? `${d}j ` : ''}${h}h ${m}m`;
}
function barClass(pct) { return pct >= 85 ? 'err' : pct >= 65 ? 'warn' : ''; }
function tempClass(t) { return t >= 60 ? 'err' : t >= 45 ? 'warn' : ''; }

function renderOp15(d) {
  const dev = d.device || {};
  const root = d.root || {};
  const cpu = d.cpu || {};
  const gpu = d.gpu || {};
  const npu = d.npu || {};
  const mem = d.memory || {};
  const load = d.load || {};
  const bat = d.battery || {};
  const modelEl = $('#op15-model');
  if (modelEl) modelEl.textContent = `OP15 · ${dev.model || 'OnePlus 15'}`;
  const subEl = $('#op15-sub');
  if (subEl) subEl.textContent = `Android ${dev.android || '?'} · ROM ${dev.rom || '?'} · ${dev.soc || dev.platform || ''} · maj ${new Date(d.collectedAt).toLocaleTimeString('fr-FR')}`;
  const badge = $('#op15-root-badge');
  if (badge) {
    badge.textContent = root.available ? 'root uid 0' : 'sans root';
    badge.className = `pill ${root.available ? 'ok' : 'err'}`;
  }

  const cpuPct = cpu.usagePercent;
  const clusters = (cpu.clusters || []).map((c) => {
    const pct = c.maxMhz ? Math.min(100, Math.round((c.avgMhz / c.maxMhz) * 100)) : 0;
    return `<div class="cluster">
      <div class="cluster-row"><span>${escapeHtml(c.policy)} · ${c.cores.length} cœurs</span><span>${c.avgMhz} / ${c.maxMhz} MHz</span></div>
      <div class="bar ${barClass(pct)}"><i style="width:${pct}%"></i></div>
    </div>`;
  }).join('');

  const npuDev = (npu.relevant && npu.relevant.length ? npu.relevant : npu.devfreq || []).filter((f) => f.name && !/kgsl-3d0|gpu/i.test(f.name)).slice(0, 3);
  const npuProp = (npu.props || []).find((p) => /hexagon|htp/i.test(p));
  const npuText = npuDev.length
    ? npuDev.map((f) => `${f.name}: ${f.curMhz ?? '?'}${f.maxMhz ? ` / ${f.maxMhz}` : ''} MHz${f.loadPercent != null ? ` · ${f.loadPercent}%` : ''}`).join('<br>')
    : (npuProp ? escapeHtml(npuProp) : '');

  const memPct = mem.usedPercent || 0;
  const batPct = bat.level != null ? bat.level : 0;
  const gpuPct = gpu.busyPercent;

  const storage = (d.storage || []).map((s) => {
    const pct = Math.min(100, Math.max(0, Number(s.usedPercent) || 0));
    return `<div class="cluster">
      <div class="cluster-row"><span>${escapeHtml(s.label || s.mount)} <span class="muted">${escapeHtml(s.mount)}${s.readOnly ? ' · lecture seule' : ''}</span></span><span>${fmtSize(s.usedKb)} / ${fmtSize(s.totalKb)} · ${pct.toFixed(0)} %</span></div>
      <div class="bar ${barClass(pct)}"><i style="width:${pct}%"></i></div>
    </div>`;
  }).join('');
  const dataSto = (d.storage || []).find((s) => s.mount === '/data') || (d.storage || [])[0];

  const procs = d.processes || [];
  const topRss = procs.length ? Math.max(1, procs[0].rssKb) : 1;
  const procRows = procs.map((p) => {
    const pct = Math.max(2, Math.round((p.rssKb / topRss) * 100));
    return `<div class="proc-row">
      <div class="proc-info"><span class="proc-name">${escapeHtml(p.name)}</span><span class="proc-mem">${p.rssMb} Mo</span></div>
      <div class="bar proc-bar"><i style="width:${pct}%"></i></div>
      <button class="proc-kill" data-pid="${p.pid}" data-name="${escapeHtml(p.name)}" title="Arrêter cette application (force-stop)">✕</button>
    </div>`;
  }).join('');

  const cards = [
    `<div class="dash-card">
      <div class="dash-top"><span class="dash-label">CPU</span><span class="dash-unit">${cpu.cores?.length || 0} cœurs</span></div>
      <div class="dash-value">${cpuPct != null ? `${cpuPct.toFixed(1)}<span class="dash-unit"> %</span>` : '—'}</div>
      ${cpuPct != null ? `<div class="bar ${barClass(cpuPct)}"><i style="width:${cpuPct}%"></i></div>` : ''}
      ${clusters || '<div class="dash-sub">Fréquences indisponibles</div>'}
    </div>`,
    `<div class="dash-card">
      <div class="dash-top"><span class="dash-label">GPU</span><span class="dash-unit">${escapeHtml(gpu.model || 'Adreno')}</span></div>
      <div class="dash-value">${gpu.freqMhz != null ? `${gpu.freqMhz}<span class="dash-unit"> MHz</span>` : '—'}</div>
      ${gpuPct != null ? `<div class="bar ${barClass(gpuPct)}"><i style="width:${gpuPct}%"></i></div>` : ''}
      <div class="dash-sub">${gpu.maxMhz ? `max ${gpu.maxMhz} MHz · ` : ''}charge ${gpu.busyPercent != null ? `${gpu.busyPercent}%` : '—'}${gpu.tempC != null ? ` · ${gpu.tempC} °C` : ''}</div>
    </div>`,
    `<div class="dash-card">
      <div class="dash-top"><span class="dash-label">NPU / HTP</span><span class="dash-unit">Hexagon</span></div>
      <div class="dash-value" style="font-size:15px">${escapeHtml((npu.summary || 'Hexagon HTP v81').split(' · ')[0])}</div>
      <div class="dash-sub">${escapeHtml(npu.summary || '')}${npuText ? `<br>${npuText}` : ''}</div>
    </div>`,
    `<div class="dash-card span-2">
      <div class="dash-top"><span class="dash-label">RAM · consommateurs</span><span class="dash-unit">${memPct}% · ${fmtGb(mem.usedKb)} / ${fmtGb(mem.totalKb)} Go</span></div>
      <div class="bar ${barClass(memPct)}"><i style="width:${Math.min(100, memPct)}%"></i></div>
      <div class="dash-sub">dispo ${fmtGb(mem.availableKb)} Go${mem.swapTotalKb ? ` · swap ${fmtGb(mem.swapTotalKb - mem.swapFreeKb)}/${fmtGb(mem.swapTotalKb)} Go` : ''} · ✕ = arrêt de l'application (force-stop)</div>
      <div class="proc-list">${procRows || '<div class="dash-sub">Processus indisponibles.</div>'}</div>
    </div>`,
    `<div class="dash-card">
      <div class="dash-top"><span class="dash-label">Charge</span><span class="dash-unit">${fmtUptime(load.uptimeSec)}</span></div>
      <div class="dash-value">${Number(load.l1 || 0).toFixed(2)}</div>
      <div class="dash-sub">load 1m / 5m / 15m : ${Number(load.l1 || 0).toFixed(2)} · ${Number(load.l5 || 0).toFixed(2)} · ${Number(load.l15 || 0).toFixed(2)}</div>
    </div>`,
    `<div class="dash-card">
      <div class="dash-top"><span class="dash-label">Batterie</span><span class="dash-unit">${escapeHtml(bat.status || '')}</span></div>
      <div class="dash-value">${bat.level != null ? `${bat.level}<span class="dash-unit"> %</span>` : '—'}</div>
      <div class="bar ${bat.level != null && bat.level <= 15 ? 'err' : ''}"><i style="width:${batPct}%"></i></div>
      <div class="dash-sub">${bat.tempC != null ? `${bat.tempC} °C` : 'temp —'}${bat.voltageMv ? ` · ${(bat.voltageMv / 1000).toFixed(2)} V` : ''}</div>
    </div>`,
    `<div class="dash-card span-2">
      <div class="dash-top"><span class="dash-label">Root / système</span><span class="pill ${root.available ? 'ok' : 'err'}">${root.available ? (root.id || 'uid 0') : 'non disponible'}</span></div>
      <div class="dash-sub">
        Magisk : ${escapeHtml(root.magisk || '—')}<br>
        SELinux : ${escapeHtml(root.selinux || '—')} · noyau ${escapeHtml(root.kernel || '—')}<br>
        ${d.rootUsed ? 'Sonde exécutée en root (su).' : 'Sonde exécutée sans root.'}
      </div>
    </div>`,
    storage ? `<div class="dash-card span-2">
      <div class="dash-top"><span class="dash-label">Stockage · partitions</span><span class="dash-unit">${dataSto ? `/data ${Math.min(100, Number(dataSto.usedPercent) || 0).toFixed(0)} %` : ''}</span></div>
      ${storage}
    </div>` : '',
  ];
  const dash = $('#op15-dash');
  if (dash) {
    dash.innerHTML = cards.join('');
    dash.querySelectorAll('.proc-kill').forEach((b) => {
      b.onclick = () => killProc(Number(b.dataset.pid), b.dataset.name, b);
    });
  }

  const tempsEl = $('#op15-temps');
  if (tempsEl) {
    const list = d.thermal || [];
    const max = d.maxTempC;
    const top = list.slice(0, 3);
    const chip = (t) => `<span class="temp-chip ${tempClass(t.tempC)}">${escapeHtml(t.type)} · ${t.tempC} °C</span>`;
    tempsEl.classList.toggle('clickable', list.length > 0);
    tempsEl.innerHTML = `
      <div class="dash-top">
        <span class="dash-label">Températures · les plus chaudes</span>
        <span class="pill ${max == null ? '' : max >= 60 ? 'err' : max >= 45 ? '' : 'ok'}">max ${max != null ? `${max} °C` : '—'}</span>
      </div>
      <div class="temp-chips">${top.length ? top.map(chip).join('') : '<span class="dash-sub">Aucune zone thermique lisible.</span>'}</div>
      ${list.length > 3 ? `<div class="temp-toggle">${tempsExpanded ? '▴ Masquer la liste' : `▾ Voir les ${list.length} zones thermiques`}</div>` : ''}
      <div class="temp-full" ${tempsExpanded ? '' : 'hidden'}>
        <div class="temp-chips">${list.map(chip).join('')}</div>
      </div>`;
    tempsEl.onclick = () => {
      if (list.length <= 3) return;
      tempsExpanded = !tempsExpanded;
      const full = tempsEl.querySelector('.temp-full');
      const toggle = tempsEl.querySelector('.temp-toggle');
      if (full) full.hidden = !tempsExpanded;
      if (toggle) toggle.textContent = tempsExpanded ? '▴ Masquer la liste' : `▾ Voir les ${list.length} zones thermiques`;
    };
  }
}

async function killProc(pid, name, btn) {
  if (!pid || !name) return;
  const old = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '…'; }
  try {
    const res = await fetch('/api/op15/kill', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ pid, name }),
    });
    const data = await res.json().catch(() => ({ error: 'réponse invalide' }));
    if (!res.ok || data.ok === false) throw new Error(data.error || 'échec');
    await loadOp15();
  } catch (e) {
    alert(`Impossible d'arrêter ${name} : ${e.message}`);
    if (btn) { btn.disabled = false; btn.textContent = old || '✕'; }
  }
}

const termHistory = [];
let termHistIdx = -1;
let tempsExpanded = false;

function fmtSize(kb) {
  const n = Number(kb || 0);
  if (n >= 1048576) return `${(n / 1048576).toFixed(1)} Go`;
  if (n >= 1024) return `${Math.round(n / 1024)} Mo`;
  return `${Math.max(0, Math.round(n))} Ko`;
}

async function runTerm(cmd) {
  const clean = String(cmd || '').trim();
  if (!clean) return;
  const out = $('#term-out');
  const root = $('#term-root')?.checked;
  const btn = $('#term-run');
  out.textContent += `${out.textContent ? '\n' : ''}$ ${clean}\n`;
  termHistory.push(clean);
  termHistIdx = termHistory.length;
  if (btn) btn.disabled = true;
  try {
    const res = await fetch('/api/op15/terminal', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ cmd: clean, root }),
    });
    const data = await res.json().catch(() => ({ error: 'réponse invalide' }));
    if (!data.ok) throw new Error(data.error || 'échec');
    out.textContent += `${data.output || '(aucune sortie)'}\n[${data.root ? 'root' : 'shell'} · ${data.durationMs} ms]\n`;
  } catch (e) {
    out.textContent += `[erreur] ${e.message}\n`;
  } finally {
    if (btn) btn.disabled = false;
    out.scrollTop = out.scrollHeight;
  }
}

let mirrorTimer = null;
let mirrorBusy = false;

function stopMirror() {
  if (mirrorTimer) {
    clearInterval(mirrorTimer);
    mirrorTimer = null;
  }
  mirrorBusy = false;
}

function refreshMirror(manual=false) {
  if (state.view !== 'screen' || document.hidden || mirrorBusy) return;
  const auto = $('#mirror-auto');
  if (manual !== true && auto && !auto.checked) return;
  const img = $('#screen-mirror');
  if (!img) return;
  mirrorBusy = true;
  img.src = authUrl(`/api/screen/frame?t=${Date.now()}`);
}

function startMirror() {
  stopMirror();
  const img = $('#screen-mirror');
  if (img) {
    img.onload = () => {
      mirrorBusy = false;
      const st = $('#mirror-status');
      if (st) st.textContent = `En direct — ${new Date().toLocaleTimeString('fr-FR')} (${img.naturalWidth}×${img.naturalHeight})`;
    };
    img.onerror = () => {
      mirrorBusy = false;
      const st = $('#mirror-status');
      if (st) st.textContent = 'Capture indisponible (adb / appareil).';
    };
  }
  refreshMirror();
  mirrorTimer = setInterval(refreshMirror, 2500);
}

async function loadEngines() {
  const data = await api('/api/engines');
  state.engines = data.engines || [];
  const list = $('#engines-list');
  if (list) {
    list.innerHTML = '';
    const icons = { qwen4: '🧠', op15: '⚡', op15_toolkit: '🧩', aicore: '✨', aiunit: '🔷', mobiinfer_shared: '💾' };
    const kinds = { engine: 'Moteur local', oem: 'OEM / Toolkit', 'on-device': 'Pont Android', storage: 'Stockage partagé (même disque)' };
    for (const e of state.engines) {
      const card = document.createElement('div');
      card.className = 'card';
      card.innerHTML = `
        <div class="eng-icon">${icons[e.key] || '•'}</div>
        <div class="grow">
          <div class="title">${escapeHtml(e.label)}</div>
          <div class="desc">${escapeHtml(e.detail || '')}</div>
          <div class="meta${e.ok ? ' ok' : ''}">${escapeHtml(kinds[e.kind] || e.kind)} · ${e.ok ? 'en ligne' : 'indisponible'}${e.baseUrl ? ` · ${escapeHtml(e.baseUrl)}` : ''}${e.latencyMs != null ? ` · ${e.latencyMs} ms` : ''}</div>
        </div>`;
      list.appendChild(card);
    }
  }
  updateEnginePill();
}

// ---------- Modèles MobiInfer : catalogue + téléchargement ----------
const modelState = { root: '', freeBytes: null, models: [], job: null };
let modelPollTimer = null;

function fmtBytes(n) {
  if (n == null || Number.isNaN(Number(n))) return '—';
  const v = Number(n);
  if (v >= 1024 ** 3) return `${(v / 1024 ** 3).toFixed(1)} Go`;
  if (v >= 1024 ** 2) return `${(v / 1024 ** 2).toFixed(0)} Mo`;
  if (v >= 1024) return `${(v / 1024).toFixed(0)} Ko`;
  return `${Math.round(v)} o`;
}
function fmtDuration(sec) {
  if (sec == null) return '';
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}
function jobIsActive(job) {
  return Boolean(job && ['preparing', 'downloading', 'verifying'].includes(job.status));
}
function stopModelPolling() {
  if (modelPollTimer) { clearInterval(modelPollTimer); modelPollTimer = null; }
}
function applyModelPolling() {
  if (jobIsActive(modelState.job)) {
    if (!modelPollTimer) modelPollTimer = setInterval(() => { refreshModelJob(); }, 1500);
  } else {
    stopModelPolling();
  }
}
async function loadModelsView() {
  const data = await api('/api/models/catalog');
  modelState.root = data.root || '';
  modelState.freeBytes = data.freeBytes;
  modelState.models = data.models || [];
  modelState.job = data.job || null;
  applyModelState();
  applyModelPolling();
}
async function refreshModelJob() {
  try {
    const { job } = await api('/api/models/download');
    const wasActive = jobIsActive(modelState.job);
    modelState.job = job || null;
    if (modelState.job && modelState.job.status === 'completed' && wasActive) {
      await loadModelsView();
      return;
    }
    applyModelState();
    applyModelPolling();
  } catch { /* prochain tick */ }
}
function applyModelState() {
  const info = $('#models-storage-info');
  if (info) info.textContent = `Dossier : ${modelState.root || '/sdcard/HexoraModels'} · espace libre : ${fmtBytes(modelState.freeBytes)} · les fichiers déjà présents sont vérifiés et réutilisés`;
  renderModelJob();
  renderModelsCatalog();
}
async function startModelDownload(id) {
  const m = modelState.models.find((x) => x.id === id);
  if (!m) return;
  const needed = Math.max(0, m.totalBytes - (Number(m.installedBytes) || 0));
  if (modelState.freeBytes != null && modelState.freeBytes < needed + 128 * 1024 * 1024) {
    alert(`Espace insuffisant : ${fmtBytes(needed)} requis, ${fmtBytes(modelState.freeBytes)} libres sur ${modelState.root}.`);
    return;
  }
  if (!confirm(`Télécharger ${m.name} (${fmtBytes(m.totalBytes)}) ?\n\nTéléchargement long (plusieurs Go) sur ton réseau, vers ${modelState.root}/${m.id}. Reprise et vérification SHA-256 automatiques.`)) return;
  try {
    const r = await api('/api/models/download', { method: 'POST', body: JSON.stringify({ id }) });
    modelState.job = r.job;
    applyModelState();
    applyModelPolling();
  } catch (e) { alert(e.message); }
}
async function modelDownloadControl(action) {
  try {
    const r = await api(`/api/models/download/${action}`, { method: 'POST', body: '{}' });
    if (r && r.job) modelState.job = r.job;
    applyModelState();
    applyModelPolling();
    if (action !== 'pause') setTimeout(() => loadModelsView().catch(() => {}), 1200);
  } catch (e) { alert(e.message); }
}
function renderModelJob() {
  const box = $('#models-job');
  if (!box) return;
  const job = modelState.job;
  if (!job) { box.style.display = 'none'; box.innerHTML = ''; return; }
  box.style.display = 'flex';
  const labels = { preparing: 'Préparation', downloading: 'Téléchargement', verifying: 'Vérification', paused: 'En pause', completed: 'Terminé', cancelled: 'Annulé', error: 'Erreur' };
  const pct = Number(job.percent) || 0;
  let detail = `${fmtBytes(job.downloadedBytes)} / ${fmtBytes(job.totalBytes)} (${pct}%)`;
  if (job.status === 'downloading' && job.speedBps) detail += ` · ${fmtBytes(job.speedBps)}/s`;
  if (job.etaSeconds != null && jobIsActive(job)) detail += ` · reste ~${fmtDuration(job.etaSeconds)}`;
  if (job.currentFile && jobIsActive(job)) detail += ` · ${job.currentFile}`;
  if (job.fileCount) detail += ` · ${Math.min(job.fileIndex || 0, job.fileCount)}/${job.fileCount} fichiers`;
  if (job.error) detail += ` · ${job.error}`;
  box.innerHTML = `
    <div class="model-job-head"><strong>${escapeHtml(job.modelId)}</strong><span class="pill">${labels[job.status] || escapeHtml(job.status)}</span></div>
    <div class="model-progress"><i style="width:${Math.max(0, Math.min(100, pct))}%"></i></div>
    <div class="desc">${escapeHtml(detail)}</div>
    <div class="meta">${escapeHtml(job.dest || '')}${job.manifestSource ? ` · manifeste ${escapeHtml(job.manifestSource)}` : ''}</div>
    <div class="row-btns" id="model-job-btns"></div>`;
  const btns = box.querySelector('#model-job-btns');
  const add = (label, cls, fn) => {
    const b = document.createElement('button');
    b.className = `btn ${cls}`;
    b.textContent = label;
    b.onclick = fn;
    btns.appendChild(b);
  };
  if (jobIsActive(job)) {
    add('Pause', 'ghost', () => modelDownloadControl('pause'));
    add('Annuler', 'ghost', () => modelDownloadControl('cancel'));
  } else if (job.status === 'paused') {
    add('Reprendre', 'primary', () => startModelDownload(job.modelId));
    add('Annuler', 'ghost', () => modelDownloadControl('cancel'));
  } else if (job.status === 'error') {
    add('Réessayer', 'primary', () => startModelDownload(job.modelId));
    add('Fermer', 'ghost', () => { modelState.job = null; applyModelState(); });
  } else if (job.status === 'cancelled') {
    add('Fermer', 'ghost', () => { modelState.job = null; applyModelState(); });
  }
}
function renderModelsCatalog() {
  const list = $('#models-catalog');
  if (!list) return;
  list.innerHTML = '';
  const job = modelState.job;
  const active = jobIsActive(job);
  for (const m of modelState.models) {
    const card = document.createElement('div');
    card.className = 'card model-dl-card';
    const isThisJob = job && job.modelId === m.id;
    let stateText;
    if (isThisJob && active) stateText = `Téléchargement ${Number(job.percent) || 0}%`;
    else if (isThisJob && job.status === 'paused') stateText = `En pause à ${Number(job.percent) || 0}%`;
    else if (isThisJob && job.status === 'error') stateText = 'Erreur (voir ci-dessus)';
    else if (m.complete) stateText = 'Installé ✓';
    else if (m.installed) stateText = `Partiel (${fmtBytes(m.installedBytes)})`;
    else stateText = 'Non téléchargé';
    card.innerHTML = `
      <div class="eng-icon">🧠</div>
      <div class="grow">
        <div class="title">${escapeHtml(m.name)}</div>
        <div class="desc">${escapeHtml(m.note || '')}</div>
        <div class="meta${m.complete ? ' ok' : ''}">${escapeHtml(m.id)} · ${fmtBytes(m.totalBytes)} · ${escapeHtml(stateText)}</div>
      </div>`;
    const btn = document.createElement('button');
    btn.className = 'btn primary';
    if (m.complete) {
      btn.textContent = 'Installé';
      btn.disabled = true;
    } else if (active && isThisJob) {
      btn.textContent = 'En cours';
      btn.disabled = true;
    } else if (active && !isThisJob) {
      btn.textContent = 'Occupé';
      btn.disabled = true;
    } else if (isThisJob && job.status === 'paused') {
      btn.textContent = 'Reprendre';
      btn.onclick = () => startModelDownload(m.id);
    } else {
      btn.textContent = 'Télécharger';
      btn.onclick = () => startModelDownload(m.id);
    }
    card.appendChild(btn);
    list.appendChild(card);
  }
}

function updateEnginePill() {
  const sel = (state.engines || []).find((e) => e.key === state.provider);
  const label = $('#engine-label');
  const dot = $('#health-dot');
  if (!label || !dot) return;
  if (!sel) {
    label.textContent = state.providers?.[state.provider]?.label || 'État inconnu';
    dot.className = 'dot';
    return;
  }
  const short = sel.key === 'qwen4' ? 'Qwen4' : sel.key === 'op15' ? 'OP15' : (sel.label || sel.key);
  label.textContent = `${short} ${sel.ok ? 'actif' : 'hors ligne'}`;
  dot.className = `dot ${sel.ok ? 'ok' : 'err'}`;
}

async function loadAutomations() {
  const items = await api('/api/automations');
  const list = $('#automations-list');
  list.innerHTML = '';
  if (!items.length) list.innerHTML = '<div class="muted">Aucune routine. Cree une automatisation ci-dessus.</div>';
  for (const a of items) {
    const card = document.createElement('div');
    card.className = 'card auto-card';
    const next = a.nextRunAt ? new Date(a.nextRunAt).toLocaleString('fr-FR') : '-';
    const last = a.lastRunAt ? new Date(a.lastRunAt).toLocaleString('fr-FR') : 'jamais';
    card.innerHTML = `
      <div class="grow">
        <div class="title">${escapeHtml(a.name)} <span class="${a.enabled ? 'badge-ok' : 'muted'}">${a.enabled ? 'active' : 'en pause'}</span></div>
        <div class="desc">${escapeHtml(a.prompt)}</div>
        <div class="meta">toutes les ${a.intervalMinutes} min · moteur ${escapeHtml(a.provider)} · dernier: ${last} · prochain: ${a.enabled ? next : '-'}</div>
        ${a.lastResult ? `<div class="summary">Dernier resultat : ${escapeHtml(a.lastResult)}</div>` : ''}
        <div class="row">
          <button class="btn ghost" data-act="run">Lancer maintenant</button>
          <button class="btn ghost" data-act="toggle">${a.enabled ? 'Mettre en pause' : 'Activer'}</button>
          ${a.lastSessionId ? '<button class="btn ghost" data-act="open">Ouvrir la session</button>' : ''}
          <button class="btn ghost" data-act="del">Supprimer</button>
        </div>
      </div>`;
    card.querySelector('[data-act="run"]').onclick = async () => {
      card.querySelector('[data-act="run"]').textContent = '...';
      try {
        const res = await api(`/api/automations/${a.id}/run`, { method: 'POST' });
        if (res.sessionId) { await loadAutomations(); await openSession(res.sessionId); }
      } catch (e) { alert(e.message); }
    };
    card.querySelector('[data-act="toggle"]').onclick = async () => {
      await api(`/api/automations/${a.id}`, { method: 'POST', body: JSON.stringify({ enabled: !a.enabled }) });
      loadAutomations().catch(() => {});
    };
    card.querySelector('[data-act="del"]').onclick = async () => {
      await api(`/api/automations/${a.id}`, { method: 'DELETE' });
      loadAutomations().catch(() => {});
    };
    const openBtn = card.querySelector('[data-act="open"]');
    if (openBtn) openBtn.onclick = () => openSession(a.lastSessionId);
    list.appendChild(card);
  }
}

async function loadTools() {
  const [tools, journal] = await Promise.all([api('/api/tools'), api('/api/tools/journal')]);
  const list = $('#tools-list');
  list.innerHTML = '';
  const groupOf = (id) => {
    if (id.startsWith('op15_toolkit')) return 'OP15 Toolkit (API 8766)';
    if (id.startsWith('tk_')) return 'OP15 Toolkit · outils natifs (63)';
    if (id.startsWith('root_')) return 'Root (su / Magisk)';
    if (id.startsWith('oem_')) return 'OEM (ColorOS / OnePlus)';
    if (id.startsWith('aicore_')) return 'IA locale — AICore / Gemini Nano';
    if (id.startsWith('aiunit_')) return 'IA locale — AI Unit (com.oplus.aiunit)';
    if (id.startsWith('web_')) return 'Recherche Web';
    if (id.startsWith('android_')) return 'Android (adb)';
    if (id.startsWith('memory_')) return 'Mémoire';
    if (id === 'device_shell') return 'Shell (optionnel)';
    return 'Harnais';
  };
  const order = ['Harnais', 'Mémoire', 'Android (adb)', 'Root (su / Magisk)', 'OEM (ColorOS / OnePlus)', 'IA locale — AICore / Gemini Nano', 'IA locale — AI Unit (com.oplus.aiunit)', 'OP15 Toolkit (API 8766)', 'OP15 Toolkit · outils natifs (63)', 'Recherche Web', 'Shell (optionnel)'];
  const byGroup = new Map();
  for (const t of tools) {
    const g = groupOf(t.id);
    if (!byGroup.has(g)) byGroup.set(g, []);
    byGroup.get(g).push(t);
  }
  for (const group of [...order, ...[...byGroup.keys()].filter((g) => !order.includes(g))]) {
    const items = byGroup.get(group);
    if (!items || !items.length) continue;
    const title = document.createElement('div');
    title.className = 'group-title';
    title.textContent = `${group} · ${items.filter((t) => t.enabled && t.available).length}/${items.length}`;
    list.appendChild(title);
    for (const t of items) {
      const card = document.createElement('div');
      card.className = 'card';
      card.innerHTML = `
        <div class="grow">
          <div class="title-row">
            <div class="title">${escapeHtml(t.id)}${t.confirm ? ' · confirmation' : ''}</div>
            <button class="pin-btn${t.pinned ? ' active' : ''}" title="${t.pinned ? 'Ne plus épingler' : 'Épingler (toujours proposé au modèle)'}">${t.pinned ? '★' : '☆'}</button>
          </div>
          <div class="desc">${escapeHtml(t.description)}</div>
          <div class="meta${t.available ? '' : ' err'}">${escapeHtml(t.kind)} · ${t.available ? 'disponible' : `indisponible (${escapeHtml(t.reason || '')})`}</div>
        </div>
        <label class="switch"><input type="checkbox" ${t.enabled ? 'checked' : ''} /><span></span></label>`;
      card.querySelector('.pin-btn').onclick = async () => {
        await api(`/api/tools/${t.id}`, { method: 'POST', body: JSON.stringify({ pinned: !t.pinned }) });
        loadTools().catch(() => {});
      };
      card.querySelector('input').onchange = async (ev) => {
        await api(`/api/tools/${t.id}`, { method: 'POST', body: JSON.stringify({ enabled: ev.target.checked }) });
        loadTools().catch(() => {});
      };
      list.appendChild(card);
    }
  }
  const jl = $('#journal-list');
  jl.innerHTML = '';
  if (!journal.length) {
    jl.innerHTML = '<div class="muted">Aucun appel d\'outil enregistré pour l\'instant.</div>';
  }
  for (const j of journal) {
    const card = document.createElement('div');
    card.className = 'card journal-item';
    const date = new Date(j.time).toLocaleString('fr-FR');
    card.innerHTML = `
      <div class="grow">
        <div class="title">${escapeHtml(j.toolId)} <span class="${j.ok ? 'badge-ok' : 'badge-err'}">${j.ok ? 'ok' : 'échec'}</span> · ${j.durationMs} ms</div>
        <div class="meta">${escapeHtml(date)}</div>
        <div class="summary">${escapeHtml(j.summary || '')}</div>
      </div>`;
    jl.appendChild(card);
  }
}

async function loadMemory() {
  const items = await api('/api/memory');
  const list = $('#memory-list');
  list.innerHTML = '';
  if (!items.length) list.innerHTML = '<div class="muted">Aucun souvenir enregistré.</div>';
  for (const m of items) {
    const card = document.createElement('div');
    card.className = 'card';
    card.innerHTML = `
      <div class="grow">
        <div class="summary">${escapeHtml(m.text)}</div>
        <div class="meta">source=${escapeHtml(m.source || '?')} · ${new Date(m.createdAt).toLocaleString('fr-FR')}</div>
      </div>
      <button class="btn ghost" title="Retirer">✕</button>`;
    card.querySelector('button').onclick = async () => {
      await api(`/api/memory/${encodeURIComponent(m.id)}`, { method: 'DELETE' });
      loadMemory().catch(() => {});
    };
    list.appendChild(card);
  }
}

async function loadAppCards() {
  const list = $('#appcards-list');
  if (!list) return;
  const items = await api('/api/app-cards');
  list.innerHTML = '';
  if (!items.length) list.innerHTML = '<div class="muted">Aucune carte d\'application.</div>';
  for (const c of items) {
    const card = document.createElement('div');
    card.className = 'card';
    card.innerHTML = `
      <div class="grow">
        <div class="title">${escapeHtml(c.package)}${c.builtin ? ' · intégrée' : ''}</div>
        <div class="desc">${escapeHtml(c.note)}</div>
      </div>
      <button class="btn ghost" title="${c.builtin ? 'Carte intégrée (réinitialisable)' : 'Supprimer'}">✕</button>`;
    card.querySelector('button').onclick = async () => {
      await api(`/api/app-cards/${encodeURIComponent(c.package)}`, { method: 'DELETE' });
      loadAppCards().catch(() => {});
    };
    list.appendChild(card);
  }
}

// ---------- fournisseurs / santé ----------
async function loadHealth() {
  try {
    const h = await api('/api/health');
    const adbTxt = h.adb?.ok ? `adb ${h.adb.devices.length} appareil(s)` : 'adb indisponible';
    $('#health-text').textContent = `backend ok · ${adbTxt}`;
  } catch {
    $('#health-text').textContent = 'backend injoignable';
  }
}

async function loadProviders() {
  state.providers = await api('/api/providers');
  const sel = $('#provider-select');
  sel.innerHTML = '';
  for (const [key, p] of Object.entries(state.providers)) {
    const opt = document.createElement('option');
    opt.value = key;
    opt.textContent = p.label || key;
    sel.appendChild(opt);
  }
  if (!state.providers[state.provider]) state.provider = Object.keys(state.providers)[0] || 'qwen4';
  sel.value = state.provider;
  const autoSel = $('#auto-provider');
  if (autoSel) {
    const prev = autoSel.value;
    autoSel.innerHTML = '';
    for (const [key, p] of Object.entries(state.providers)) {
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = p.label || key;
      autoSel.appendChild(opt);
    }
    if (state.providers[prev]) autoSel.value = prev;
    else autoSel.value = state.provider;
  }
}

async function testProvider() {
  const dlg = $('#settings-dialog');
  const key = dlg.dataset.key;
  const out = $('#settings-test');
  out.textContent = 'Test en cours...';
  try {
    const r = await api(`/api/providers/${key}/test`, { method: 'POST' });
    out.textContent = r.ok
      ? `OK HTTP ${r.status} en ${r.latencyMs} ms — ${String(r.body || '').slice(0, 120)}`
      : `ECHEC ${r.status || ''} ${r.error || ''} (${r.endpoint || ''})`;
  } catch (e) {
    out.textContent = `Erreur test : ${e.message}`;
  }
}

async function onProviderChange() {
  const value = $('#provider-select').value;
  state.provider = value;
  localStorage.setItem('hexora.provider', value);
  if (state.sessionId) {
    try { await api(`/api/sessions/${state.sessionId}/model`, { method: 'POST', body: JSON.stringify({ provider: value }) }); } catch {}
  }
  await loadEngines().catch(() => {});
}

function openSettings() {
  const key = state.provider;
  const p = state.providers[key];
  if (!p) return;
  const fields = $('#settings-fields');
  const field = (label, name, value, type = 'text', extra = '') => `
    <label class="field">${label}
      <input data-name="${name}" type="${type}" value="${escapeHtml(value ?? '')}" ${extra} />
    </label>`;
  const check = (label, name, checked) => `
    <label class="field row"><span>${label}</span><input data-name="${name}" type="checkbox" ${checked ? 'checked' : ''} /></label>`;
  fields.innerHTML =
    field('Libellé', 'label', p.label) +
    field('URL de base (…/v1)', 'baseUrl', p.baseUrl) +
    field('Modèle', 'model', p.model) +
    field('Clé API (laisser vide pour changer)', 'apiKey', '', 'password') +
    field('max_tokens', 'maxTokens', p.maxTokens, 'number') +
    check('Tool calling natif', 'supportsTools', p.supportsTools) +
    check('Vision (image_url)', 'supportsVision', p.supportsVision) +
    check('Streaming SSE', 'stream', p.stream) +
    check('enable_thinking=false (Qwen3.5/OP15)', 'thinkingKwarg', p.thinkingKwarg);
  const dlg = $('#settings-dialog');
  dlg.dataset.key = key;
  $('#settings-test').textContent = '';
  dlg.showModal();
}

async function saveSettings() {
  const dlg = $('#settings-dialog');
  const key = dlg.dataset.key;
  const body = {};
  dlg.querySelectorAll('[data-name]').forEach((el) => {
    if (el.type === 'checkbox') body[el.dataset.name] = el.checked;
    else if (el.dataset.name === 'maxTokens') body.maxTokens = Number(el.value) || 768;
    else if (el.dataset.name === 'apiKey') { if (el.value.trim()) body.apiKey = el.value.trim(); }
    else body[el.dataset.name] = el.value;
  });
  try {
    await api(`/api/providers/${key}`, { method: 'POST', body: JSON.stringify(body) });
    dlg.close();
    await loadProviders();
    await loadHealth();
  } catch (e) {
    alert(e.message);
  }
}

// ---------- événements ----------
function autoGrow() {
  const ta = $('#input');
  ta.style.height = 'auto';
  ta.style.height = `${Math.min(ta.scrollHeight, 160)}px`;
}

// ---------- voix (Web Speech API du navigateur) ----------
let recog = null;

function updateSpeakBtn() {
  const b = $('#speak-btn');
  if (b) b.setAttribute('aria-pressed', String(Boolean(state.tts)));
}

function speakText(text) {
  if (!state.tts) return;
  try {
    const clean = String(text || '')
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/[#*`_>]/g, ' ')
      .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
      .slice(0, 1200);
    if (!('speechSynthesis' in window)) {
      // WebView Android : pas de Web Speech API, lecture par le TTS natif du téléphone.
      api('/api/oem/speak', { method: 'POST', body: JSON.stringify({ text: clean }) }).catch(() => {});
      return;
    }
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(clean);
    u.lang = 'fr-FR';
    speechSynthesis.speak(u);
  } catch {}
}

function toggleSpeak() {
  state.tts = !state.tts;
  localStorage.setItem('hexora.tts', state.tts ? '1' : '0');
  updateSpeakBtn();
  if (!state.tts && 'speechSynthesis' in window) speechSynthesis.cancel();
}

let micBusy = false;
async function toggleMic() {
  if (micBusy) return;
  const btn = $('#mic-btn');
  const input = $('#input');
  micBusy = true;
  btn?.setAttribute('aria-pressed', 'true');
  try {
    // STT natif Android via le pont (SpeechRecognizer), fonctionne dans la WebView.
    const res = await api('/api/oem/listen', { method: 'POST', body: JSON.stringify({ language: 'fr-FR', timeout_ms: 6000 }) });
    if (res && res.ok && res.text) {
      const base = (input?.value || '').trim();
      if (input) {
        input.value = base ? `${base} ${res.text}` : res.text;
        autoGrow();
        input.focus();
      }
    } else if (res && res.text && /Aucune parole/i.test(res.text)) {
      if (input) input.placeholder = 'Aucune parole reconnue — réessaie et parle plus près du micro.';
    } else {
      alert((res && (res.error || res.text)) || 'Aucune parole reconnue');
    }
  } catch (e) {
    alert(`Micro indisponible : ${e.message}`);
  } finally {
    micBusy = false;
    btn?.setAttribute('aria-pressed', 'false');
  }
}

function init() {
  setupProfiler();
  document.querySelectorAll('.tab').forEach((t) => {
    t.onclick = () => { switchView(t.dataset.view); closeDrawer(); };
  });
  $('#menu-btn').onclick = openDrawer;
  $('#drawer-close').onclick = closeDrawer;
  $('#drawer-backdrop').onclick = closeDrawer;
  $('#engine-pill').onclick = () => { switchView('engines'); };
  $('#engines-refresh').onclick = () => { loadEngines().catch((e) => alert(e.message)); loadModelsView().catch((e) => alert(e.message)); };
$('#models-refresh').onclick = () => loadModelsView().catch((e) => alert(e.message));
  $('#mode-btn').onclick = cycleMode;
  updateModeBtn();
  document.querySelectorAll('.chip[data-quick]').forEach((c) => {
    c.onclick = () => {
      const q = c.dataset.quick === 'screen'
        ? "Utilise android_screenshot pour capturer l'écran actuel, puis décris ce qui est affiché."
        : c.dataset.quick === 'ui'
          ? "Utilise android_ui pour lire l'écran actuel et résume ce qui est affiché."
          : c.dataset.quick === 'web'
            ? "Utilise web_research pour rechercher les dernières actualités sur Android 16, puis synthétise en citant [SOURCE n]."
            : "Utilise android_launch pour ouvrir com.android.settings (Paramètres Android).";
      switchView('chat');
      sendMessage(q);
    };
  });
  $('#new-chat').onclick = newChat;
  $('#provider-select').onchange = onProviderChange;
  $('#btn-settings').onclick = openSettings;
  $('#settings-save').onclick = saveSettings;
  $('#settings-close').onclick = () => $('#settings-dialog').close();
  $('#settings-test-btn').onclick = testProvider;
  $('#stop-btn').onclick = stopStream;
  $('#mic-btn').onclick = toggleMic;
  $('#speak-btn').onclick = toggleSpeak;
  updateSpeakBtn();
  $('#attach-btn').onclick = () => $('#file-input').click();
  const mirrorImg = $('#screen-mirror');
  if (mirrorImg) mirrorImg.onclick = () => refreshMirror(true);
  const mirrorAuto = $('#mirror-auto');
  if (mirrorAuto) mirrorAuto.onchange = refreshMirror;

  // OP15 : terminal + rafraichissement manuel
  const termOut = $('#term-out');
  if (termOut) termOut.textContent = 'Prêt — commandes exécutées sur le téléphone via adb (root coché = su).\n';
  $('#op15-refresh').onclick = () => loadOp15();
  $('#gmail-save').onclick = () => saveGmailConfig().catch((e) => alert(e.message));
  $('#gmail-connect').onclick = connectGmail;
  $('#gmail-disconnect').onclick = async () => {
    await api('/api/gmail/disconnect', { method: 'POST' }).catch(() => {});
    loadGmailStatus().catch(() => {});
  };
  $('#mcp-add').onclick = async () => {
    const name = $('#mcp-name').value.trim();
    const url = $('#mcp-url').value.trim();
    const headers = $('#mcp-headers').value.trim();
    if (!name || !url) { alert('Nom et URL MCP requis'); return; }
    try {
      const r = await api('/api/mcp/servers', { method: 'POST', body: JSON.stringify({ name, url, headers: headers || undefined }) });
      if (r.error) alert(`Serveur ajouté mais erreur de connexion : ${r.error}`);
      $('#mcp-name').value = '';
      $('#mcp-url').value = '';
      $('#mcp-headers').value = '';
      await loadMcpServers();
    } catch (e) { alert(e.message); }
  };
  $('#term-clear').onclick = () => { if (termOut) termOut.textContent = 'Prêt.\n'; };
  $('#term-form').onsubmit = (ev) => {
    ev.preventDefault();
    const inp = $('#term-input');
    const cmd = inp.value;
    inp.value = '';
    runTerm(cmd);
  };
  document.querySelectorAll('#term-presets .chip').forEach((b) => {
    b.onclick = () => runTerm(b.dataset.cmd);
  });
  $('#term-input').addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowUp') {
      if (termHistIdx > 0) { termHistIdx--; ev.target.value = termHistory[termHistIdx] || ''; }
      ev.preventDefault();
    } else if (ev.key === 'ArrowDown') {
      if (termHistIdx < termHistory.length - 1) { termHistIdx++; ev.target.value = termHistory[termHistIdx] || ''; }
      else { termHistIdx = termHistory.length; ev.target.value = ''; }
      ev.preventDefault();
    }
  });
  $('#file-input').onchange = async (ev) => {
    const file = ev.target.files?.[0];
    ev.target.value = '';
    if (!file) return;
    if (file.type.startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp|heic|heif)$/i.test(file.name || '')) {
      try {
        const image = await fileToResizedDataUrl(file, 768, 0.85);
        state.attachment = { kind: 'image', name: file.name, image };
        renderAttachmentChip();
      } catch (e) {
        alert(`Image illisible : ${e.message}`);
      }
      return;
    }
    if (file.size > 200000) { alert('Fichier trop volumineux (max 200 Ko).'); return; }
    const text = await file.text();
    state.attachment = { kind: 'text', name: file.name, text: text.slice(0, 20000) };
    renderAttachmentChip();
  };
  $('#appcard-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const pkg = $('#appcard-pkg').value.trim();
    const note = $('#appcard-note').value.trim();
    if (!pkg || !note) return;
    try {
      await api('/api/app-cards', { method: 'POST', body: JSON.stringify({ package: pkg, note }) });
      $('#appcard-pkg').value = '';
      $('#appcard-note').value = '';
      await loadAppCards();
    } catch (e) { alert(e.message); }
  };

  $('#auto-refresh').onclick = () => loadAutomations().catch((e) => alert(e.message));
  $('#auto-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const name = $('#auto-name').value.trim();
    const prompt = $('#auto-prompt').value.trim();
    const intervalMinutes = Number($('#auto-interval').value) || 60;
    const provider = $('#auto-provider').value || state.provider;
    if (!name || !prompt) return;
    try {
      await api('/api/automations', { method: 'POST', body: JSON.stringify({ name, prompt, intervalMinutes, provider }) });
      $('#auto-name').value = '';
      $('#auto-prompt').value = '';
      await loadAutomations();
    } catch (e) { alert(e.message); }
  };

  $('#composer').onsubmit = (ev) => {
    ev.preventDefault();
    const input = $('#input');
    const text = input.value;
    if ((!text.trim() && !state.attachment) || state.streaming) return;
    input.value = '';
    autoGrow();
    sendMessage(text);
  };
  $('#input').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey) {
      ev.preventDefault();
      $('#composer').requestSubmit();
    }
  });
  $('#input').addEventListener('input', autoGrow);

  $('#tools-refresh').onclick = () => loadTools().catch((e) => alert(e.message));
  $('#journal-clear').onclick = async () => {
    await api('/api/tools/journal', { method: 'DELETE' });
    loadTools().catch(() => {});
  };
  $('#notes-refresh').onclick = () => loadNotes().catch((e) => alert(e.message));
  $('#notes-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const inp = $('#notes-input');
    if (!inp.value.trim()) return;
    await api('/api/notes', { method: 'POST', body: JSON.stringify({ text: inp.value.trim() }) });
    inp.value = '';
    loadNotes().catch(() => {});
  };

  // Photo & retouche
  $('#photo-pick').onclick = () => $('#photo-input').click();
  $('#photo-input').onchange = async (ev) => {
    const file = ev.target.files?.[0];
    ev.target.value = '';
    if (!file) return;
    try { await preparePhoto(file); } catch (e) { alert(e.message); }
  };
  ['photo-bright', 'photo-contrast', 'photo-sat'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('input', () => { syncPhotoLabels(); renderPhoto(); });
  });
  const grayEl = $('#photo-gray');
  if (grayEl) grayEl.onchange = renderPhoto;
  $('#photo-rotate').onclick = () => { photoRot = (photoRot + 1) % 4; renderPhoto(); };
  $('#photo-flip').onclick = () => { photoFlip = !photoFlip; renderPhoto(); };
  $('#photo-download').onclick = () => {
    const url = photoDataUrl();
    if (!url) return;
    const a = document.createElement('a');
    a.href = url;
    a.download = `hexora-retouche-${Date.now()}.jpg`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    $('#photo-status').textContent = 'Image retouchée téléchargée.';
  };
  $('#photo-ocr').onclick = async () => {
    const url = photoDataUrl();
    if (!url) return;
    const out = $('#photo-ocr-out');
    const btn = $('#photo-ocr');
    if (out) { out.hidden = false; out.textContent = 'OCR en cours (ML Kit on-device)…'; }
    if (btn) btn.disabled = true;
    try {
      const res = await api('/api/ocr', { method: 'POST', body: JSON.stringify({ image: url }) });
      if (!res.ok) throw new Error(res.error || 'OCR impossible');
      if (out) out.textContent = res.text;
      $('#photo-status').textContent = `OCR terminé (${res.text.length} caractères reconnus).`;
    } catch (e) {
      if (out) out.textContent = `Erreur OCR : ${e.message}`;
    } finally {
      if (btn) btn.disabled = false;
    }
  };
  $('#photo-send').onclick = () => {
    const url = photoDataUrl();
    if (!url) return;
    state.attachment = { kind: 'image', name: 'retouche.jpg', image: url };
    renderAttachmentChip();
    switchView('chat');
    sendMessage('Analyse cette image retouchée et décris-la.');
  };

  $('#memory-refresh').onclick = () => loadMemory().catch((e) => alert(e.message));
  $('#memory-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const input = $('#memory-input');
    if (!input.value.trim()) return;
    await api('/api/memory', { method: 'POST', body: JSON.stringify({ text: input.value.trim() }) });
    input.value = '';
    loadMemory().catch(() => {});
  };

  bindSuggestions();
  hideEmpty(); // s'assure que l'état vide initial est reconstruit proprement
  renderEmptyState();
  Promise.all([loadHealth(), loadProviders(), loadSessions()]).then(() => loadEngines()).catch(() => {});
  setInterval(() => { loadHealth(); if (state.view === 'chat') loadEngines().catch(() => {}); }, 20000);
  const startView = new URLSearchParams(location.search).get('view');
  if (startView && ['chat', 'performance', 'op15', 'tools', 'memory', 'automations', 'engines', 'screen', 'notes', 'photo'].includes(startView)) switchView(startView);
}

init();
