/**
 * Téléchargeur des modèles MobiInfer (mêmes dépôts publics + manifeste SHA256SUMS).
 * - un seul téléchargement actif à la fois ;
 * - reprise HTTP Range + vérification SHA-256 par fichier ;
 * - état persistant `.hexora-state.json` pour ne pas re-hacher les gros fichiers déjà complets ;
 * - destination : /sdcard/HexoraModels/<id>/ (détecté ensuite par shared_models, zéro copie).
 */
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { MODEL_CATALOG, getCatalogModel, defaultModelsRoot } from './model-catalog.mjs';

const STATE_FILE = '.hexora-state.json';
const CHUNK_HASH = 4 * 1024 * 1024;

let job = null;
let running = false;
let controller = null;
let stopReason = null;
let activeToken = null;

class HttpError extends Error {
  constructor(message, status = 500, code = '') {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function now() { return Date.now(); }
function gb(n) { return `${(n / (1024 ** 3)).toFixed(1)} Go`; }
function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
    const t = setTimeout(() => { signal?.removeEventListener('abort', onAbort); resolve(); }, ms);
    const onAbort = () => { clearTimeout(t); reject(Object.assign(new Error('aborted'), { name: 'AbortError' })); };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}
function abortError() { return Object.assign(new Error('aborted'), { name: 'AbortError' }); }
function throwIfAborted(signal) { if (signal?.aborted) throw abortError(); }

function encodePath(rel) {
  const clean = String(rel || '').trim().replace(/^\/+/, '');
  if (!clean) throw new Error('chemin vide');
  const parts = clean.split('/');
  for (const p of parts) {
    if (!p || p === '.' || p === '..' || /[\x00-\x1f\x7f]/.test(p)) throw new Error(`chemin invalide: ${rel}`);
  }
  return parts.map((p) => encodeURIComponent(p)).join('/');
}
function encodeRepo(repo) {
  const r = String(repo || '').trim().replace(/^\/+|\/+$/g, '');
  if (!r || !r.includes('/')) throw new Error(`dépôt invalide: ${repo}`);
  return r.split('/').map((p) => encodeURIComponent(p)).join('/');
}

export function buildModelSources(model, relativePath) {
  const p = encodePath(relativePath);
  const out = [];
  if (model.msRepo) {
    out.push({ label: 'ModelScope', url: `https://www.modelscope.cn/models/${encodeRepo(model.msRepo)}/resolve/${encodeURIComponent(model.msBranch || 'master')}/${p}` });
  }
  if (model.hfRepo) {
    out.push({ label: 'HuggingFace', url: `https://huggingface.co/${encodeRepo(model.hfRepo)}/resolve/${encodeURIComponent(model.hfBranch || 'main')}/${p}` });
  }
  return out;
}

function parseManifest(text) {
  const entries = [];
  const seen = new Set();
  for (const line of String(text || '').split(/\r?\n/)) {
    const m = line.trim().match(/^([0-9a-fA-F]{64})\s+\*?(.+)$/);
    if (!m) continue;
    const rel = m[2].trim();
    try { encodePath(rel); } catch { continue; }
    if (seen.has(rel)) continue;
    seen.add(rel);
    entries.push({ path: rel, sha256: m[1].toLowerCase() });
  }
  return entries;
}

function resolveInside(root, rel) {
  const clean = String(rel || '').replace(/^\/+/, '');
  const target = path.resolve(root, clean);
  const base = path.resolve(root);
  if (target !== base && !target.startsWith(base + path.sep)) throw new Error(`chemin hors destination: ${rel}`);
  return target;
}

function dirStats(dir) {
  let files = 0;
  let bytes = 0;
  const walk = (d) => {
    let list;
    try { list = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
    for (const e of list) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) { walk(p); continue; }
      if (!e.isFile() || e.name === STATE_FILE) continue;
      try { files += 1; bytes += fs.statSync(p).size; } catch { /* ignore */ }
    }
  };
  walk(dir);
  return { files, bytes };
}

function freeBytes(dir) {
  try {
    const st = fs.statfsSync(dir);
    return Number(st.bavail) * Number(st.bsize);
  } catch { return null; }
}

function readState(dest) {
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(dest, STATE_FILE), 'utf8'));
    return raw && typeof raw === 'object' && raw.files && typeof raw.files === 'object' ? raw : { files: {} };
  } catch { return { files: {} }; }
}

function writeState(dest, state) {
  try {
    const tmp = path.join(dest, `${STATE_FILE}.tmp`);
    fs.writeFileSync(tmp, JSON.stringify(state));
    fs.renameSync(tmp, path.join(dest, STATE_FILE));
  } catch { /* non bloquant */ }
}

function hashFilePrefix(filePath, hasher, signal) {
  return new Promise((resolve, reject) => {
    let fd;
    try { fd = fs.openSync(filePath, 'r'); } catch (e) { reject(e); return; }
    const buf = Buffer.allocUnsafe(CHUNK_HASH);
    const step = () => {
      try {
        if (signal?.aborted) throw abortError();
        const n = fs.readSync(fd, buf, 0, CHUNK_HASH, null);
        if (n <= 0) { fs.closeSync(fd); resolve(); return; }
        hasher.update(buf.subarray(0, n));
        setImmediate(step);
      } catch (e) {
        try { fs.closeSync(fd); } catch { /* ignore */ }
        reject(e);
      }
    };
    step();
  });
}

async function fileMatches(filePath, expectedSha, signal) {
  const hasher = crypto.createHash('sha256');
  await hashFilePrefix(filePath, hasher, signal);
  return hasher.digest('hex') === expectedSha;
}

function updateProgress(j, force = false) {
  const t = now();
  if (force || t - (j._lastSampleAt || 0) >= 500) {
    const dt = t - (j._lastSampleAt || t);
    const db = j.downloadedBytes - (j._lastSampleBytes || j.downloadedBytes);
    if (dt > 0 && db >= 0) {
      const inst = (db * 1000) / dt;
      j.speedBps = j.speedBps ? j.speedBps * 0.7 + inst * 0.3 : inst;
    }
    j._lastSampleAt = t;
    j._lastSampleBytes = j.downloadedBytes;
  }
  j.updatedAt = t;
  j.percent = j.totalBytes > 0 ? Math.min(100, Math.round((j.downloadedBytes / j.totalBytes) * 10000) / 100) : 0;
  j.etaSeconds = j.speedBps > 0 && j.totalBytes > j.downloadedBytes
    ? Math.round((j.totalBytes - j.downloadedBytes) / j.speedBps)
    : null;
}

async function fetchManifest(model, signal) {
  const rel = model.manifestFile || 'SHA256SUMS';
  const sources = buildModelSources(model, rel);
  if (!sources.length) throw new Error(`Aucun dépôt configuré pour ${model.id}`);
  let lastErr = null;
  for (const source of sources) {
    try {
      const res = await fetch(source.url, {
        signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
        headers: { 'User-Agent': 'HexoraHarness/1.0' },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status} sur ${source.url}`);
      const text = await res.text();
      const entries = parseManifest(text);
      if (!entries.length) throw new Error(`manifeste vide/invalide: ${source.url}`);
      return { entries, source };
    } catch (e) {
      if (signal?.aborted) throw abortError();
      lastErr = e;
    }
  }
  throw new Error(`Manifeste ${rel} introuvable (${model.msRepo || model.hfRepo}): ${lastErr?.message || 'inconnu'}`);
}

function updateFileJob(j, f) {
  j.currentFile = f.path;
  j.currentBytes = f.bytes || 0;
  j.downloadedBytes = (j.completedBytes || 0) + (f.bytes || 0);
  updateProgress(j);
}

async function streamFileAttempt(model, source, entry, filePath, j, f, state, signal, stateRef) {
  let fd = null;
  let idleTimer = null;
  const reqCtrl = new AbortController();
  const onJobAbort = () => reqCtrl.abort();
  if (signal.aborted) reqCtrl.abort(); else signal.addEventListener('abort', onJobAbort, { once: true });
  const armIdle = () => {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => reqCtrl.abort(), 60000);
  };
  const cleanup = () => {
    if (idleTimer) clearTimeout(idleTimer);
    signal.removeEventListener('abort', onJobAbort);
    if (fd != null) { try { fs.closeSync(fd); } catch { /* ignore */ } fd = null; }
  };
  try {
    const headers = { 'User-Agent': 'HexoraHarness/1.0' };
    if (stateRef.size > 0) headers.Range = `bytes=${stateRef.size}-`;
    armIdle();
    const res = await fetch(source.url, { headers, signal: reqCtrl.signal });
    if (res.status === 416 && stateRef.size > 0) {
      try { await res.body?.cancel(); } catch { /* ignore */ }
      const digest = stateRef.hasher.copy().digest('hex');
      if (digest === entry.sha256) {
        j.completedBytes += stateRef.size;
        j.downloadedBytes = j.completedBytes;
        f.bytes = stateRef.size; f.status = 'done';
        state.files[entry.path] = { sha256: entry.sha256, bytes: stateRef.size };
        writeState(j.dest, state);
        updateProgress(j, true);
        cleanup();
        return true;
      }
      try { fs.unlinkSync(filePath); } catch { /* ignore */ }
      stateRef.size = 0;
      stateRef.hasher = crypto.createHash('sha256');
      f.bytes = 0;
      throw new Error(`416 pour ${entry.path} (fichier partiel incohérent)`);
    }
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.text()).replace(/\s+/g, ' ').slice(0, 100); } catch { /* ignore */ }
      throw new Error(`HTTP ${res.status} ${source.label}${detail ? ` : ${detail}` : ''}`);
    }
    const useRange = stateRef.size > 0 && res.status === 206 && Boolean(res.headers.get('content-range'));
    if (!useRange) {
      // 200 : le serveur ignore Range (ou fichier absent) -> réécriture complète depuis zéro
      stateRef.size = 0;
      stateRef.hasher = crypto.createHash('sha256');
      f.bytes = 0;
      fd = fs.openSync(filePath, 'w');
      fs.closeSync(fd); fd = null;
    }
    fd = fs.openSync(filePath, 'r+');
    for await (const chunk of res.body) {
      if (signal.aborted) throw abortError();
      armIdle();
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      fs.writeSync(fd, buf, 0, buf.length, stateRef.size);
      stateRef.hasher.update(buf);
      stateRef.size += buf.length;
      f.bytes = stateRef.size;
      updateFileJob(j, f);
    }
    cleanup();
    const digest = stateRef.hasher.digest('hex');
    if (digest !== entry.sha256) {
      try { fs.unlinkSync(filePath); } catch { /* ignore */ }
      stateRef.size = 0;
      stateRef.hasher = crypto.createHash('sha256');
      f.bytes = 0;
      throw new Error(`SHA-256 invalide pour ${entry.path} (attendu ${entry.sha256.slice(0, 12)}…, obtenu ${digest.slice(0, 12)}…)`);
    }
    j.completedBytes += stateRef.size;
    j.downloadedBytes = j.completedBytes;
    f.bytes = stateRef.size; f.status = 'done';
    state.files[entry.path] = { sha256: entry.sha256, bytes: stateRef.size };
    writeState(j.dest, state);
    updateProgress(j, true);
    return true;
  } catch (e) {
    cleanup();
    // Si le fichier contient des octets au-delà de ceux déjà hachés (écriture interrompue),
    // on les tronque pour que le prochain Range reparte exactement à stateRef.size.
    try {
      const st = fs.statSync(filePath);
      if (st.size > stateRef.size) {
        fs.truncateSync(filePath, stateRef.size);
      } else if (st.size < stateRef.size) {
        stateRef.size = st.size;
        stateRef.hasher = crypto.createHash('sha256');
        if (st.size > 0) await hashFilePrefix(filePath, stateRef.hasher, signal);
      }
    } catch { /* fichier absent */ }
    f.bytes = stateRef.size;
    updateFileJob(j, f);
    throw e;
  }
}

async function downloadOneFile(model, entry, filePath, j, f, state, signal) {
  const sources = buildModelSources(model, entry.path);
  if (!sources.length) throw new Error(`Aucun miroir pour ${entry.path}`);
  fs.mkdirSync(path.dirname(filePath), { recursive: true });

  let size = 0;
  try { size = fs.statSync(filePath).size; } catch { /* absent */ }
  const stateRef = { size, hasher: crypto.createHash('sha256') };
  if (size > 0) await hashFilePrefix(filePath, stateRef.hasher, signal);
  f.bytes = size;
  updateFileJob(j, f);

  const maxAttempts = 8;
  let lastErr = null;
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    throwIfAborted(signal);
    for (const source of sources) {
      throwIfAborted(signal);
      try {
        await streamFileAttempt(model, source, entry, filePath, j, f, state, signal, stateRef);
        return;
      } catch (e) {
        if (signal?.aborted) throw abortError();
        lastErr = e;
      }
    }
    // aucun miroir n'a abouti : attendre un peu puis reprendre exactement où on s'est arrêté
    if (attempt < maxAttempts - 1) {
      await sleep(Math.min(8000, 800 * (2 ** Math.min(attempt, 4))), signal);
    }
  }
  throw new Error(`Téléchargement de ${entry.path} échoué après ${maxAttempts} tentatives : ${lastErr?.message || 'erreur inconnue'}`);
}

async function runJob(model, j, signal, token) {
  try {
    const { entries, source } = await fetchManifest(model, signal);
    throwIfAborted(signal);
    j.manifestSource = source.label;
    j.manifestUrl = source.url;
    j.files = entries.map((e) => ({ path: e.path, sha256: e.sha256, bytes: 0, status: 'pending' }));
    j.fileCount = j.files.length;
    j.fileIndex = 0;
    j.status = 'downloading';
    j.updatedAt = now();

    const state = readState(j.dest);

    for (let i = 0; i < entries.length; i++) {
      throwIfAborted(signal);
      const e = entries[i];
      const f = j.files[i];
      j.fileIndex = i;
      f.status = 'checking';
      updateFileJob(j, f);
      const filePath = resolveInside(j.dest, e.path);

      // Déjà téléchargé et vérifié lors d'une session précédente ?
      const known = state.files[e.path];
      let statSize = 0;
      try { statSize = fs.statSync(filePath).size; } catch { /* absent */ }
      if (known && known.sha256 === e.sha256 && known.bytes === statSize && statSize > 0) {
        f.bytes = statSize; f.status = 'done';
        j.completedBytes += statSize;
        j.downloadedBytes = j.completedBytes;
        updateProgress(j, true);
        continue;
      }
      if (statSize > 0) {
        f.status = 'verifying';
        if (await fileMatches(filePath, e.sha256, signal)) {
          f.bytes = statSize; f.status = 'done';
          j.completedBytes += statSize;
          j.downloadedBytes = j.completedBytes;
          state.files[e.path] = { sha256: e.sha256, bytes: statSize };
          writeState(j.dest, state);
          updateProgress(j, true);
          continue;
        }
      }
      f.status = 'downloading';
      await downloadOneFile(model, e, filePath, j, f, state, signal);
      j.fileIndex = i + 1;
    }

    j.currentFile = '';
    j.currentBytes = 0;
    j.downloadedBytes = j.completedBytes;
    j.percent = 100;
    j.etaSeconds = 0;
    j.status = 'completed';
    j.completedAt = now();
    j.updatedAt = j.completedAt;
  } catch (e) {
    if (signal?.aborted || e?.name === 'AbortError') {
      j.status = stopReason === 'cancelled' ? 'cancelled' : 'paused';
      j.error = null;
    } else {
      j.status = 'error';
      j.error = e?.message || String(e);
    }
    j.updatedAt = now();
  } finally {
    if (activeToken === token) {
      running = false;
      controller = null;
      stopReason = null;
    }
  }
}

function publicJob(j) {
  if (!j) return null;
  return {
    id: j.id,
    modelId: j.modelId,
    dest: j.dest,
    status: j.status,
    startedAt: j.startedAt,
    updatedAt: j.updatedAt,
    completedAt: j.completedAt || null,
    totalBytes: j.totalBytes,
    downloadedBytes: j.downloadedBytes,
    completedBytes: j.completedBytes,
    percent: j.percent,
    speedBps: j.speedBps,
    etaSeconds: j.etaSeconds,
    currentFile: j.currentFile,
    currentBytes: j.currentBytes,
    fileIndex: j.fileIndex,
    fileCount: j.fileCount,
    manifestSource: j.manifestSource || null,
    manifestUrl: j.manifestUrl || null,
    error: j.error || null,
    files: (j.files || []).map((f) => ({ path: f.path, sha256: f.sha256, bytes: f.bytes || 0, status: f.status })),
  };
}

export function getDownloadJob() {
  return publicJob(job);
}

export function isDownloadRunning() {
  return running;
}

export function startModelDownload(modelId) {
  const model = getCatalogModel(modelId);
  if (!model) throw new HttpError(`Modèle inconnu: ${modelId}`, 404, 'UNKNOWN_MODEL');
  if (running) {
    throw new HttpError(`Téléchargement déjà en cours (${job?.modelId})`, 409, 'BUSY');
  }
  const root = defaultModelsRoot();
  try { fs.mkdirSync(root, { recursive: true }); } catch (e) {
    throw new HttpError(`Impossible de créer ${root}: ${e.message}`, 500, 'MKDIR');
  }
  const free = freeBytes(root);
  const dest = path.join(root, model.id);
  // Reprise : seuls les octets manquants doivent encore tenir sur le disque.
  const needed = Math.max(0, model.totalBytes - dirStats(dest).bytes);
  const margin = 128 * 1024 * 1024;
  if (free != null && free < needed + margin) {
    throw new HttpError(`Espace insuffisant sur ${root} : ${gb(needed)} requis, ${gb(free)} libres`, 409, 'NO_SPACE');
  }
  try { fs.mkdirSync(dest, { recursive: true }); } catch (e) {
    throw new HttpError(`Impossible de créer ${dest}: ${e.message}`, 500, 'MKDIR');
  }
  stopReason = null;
  controller = new AbortController();
  running = true;
  const token = Symbol('download');
  activeToken = token;
  job = {
    modelId: model.id,
    id: model.id,
    dest,
    status: 'preparing',
    startedAt: now(),
    updatedAt: now(),
    completedAt: null,
    totalBytes: model.totalBytes,
    downloadedBytes: 0,
    completedBytes: 0,
    percent: 0,
    speedBps: 0,
    etaSeconds: null,
    currentFile: '',
    currentBytes: 0,
    fileIndex: 0,
    fileCount: 0,
    manifestSource: null,
    manifestUrl: null,
    error: null,
    files: [],
    _lastSampleAt: now(),
    _lastSampleBytes: 0,
  };
  const activeJob = job;
  runJob(model, activeJob, controller.signal, token).catch((e) => {
    if (activeJob.status !== 'cancelled') {
      activeJob.status = 'error'; activeJob.error = e.message; activeJob.updatedAt = now();
    }
  });
  return publicJob(job);
}

export function pauseModelDownload() {
  if (running && controller) {
    stopReason = 'paused';
    try { controller.abort(); } catch { /* ignore */ }
    if (job && (job.status === 'preparing' || job.status === 'downloading' || job.status === 'verifying')) {
      job.status = 'paused';
      job.updatedAt = now();
    }
  }
  return publicJob(job);
}

export function cancelModelDownload() {
  if (running && controller) {
    stopReason = 'cancelled';
    try { controller.abort(); } catch { /* ignore */ }
  }
  if (job && job.status !== 'completed') {
    job.status = 'cancelled';
    job.updatedAt = now();
  }
  return publicJob(job);
}

export function catalogWithState() {
  const root = defaultModelsRoot();
  let free = freeBytes(root);
  if (free == null) {
    // le dossier n'existe pas encore : espace du dossier parent (/sdcard ou /)
    try { fs.mkdirSync(root, { recursive: true }); free = freeBytes(root); } catch { /* ignore */ }
  }
  const models = MODEL_CATALOG.map((m) => {
    const dest = path.join(root, m.id);
    const stats = dirStats(dest);
    return {
      ...m,
      dest,
      installedBytes: stats.bytes,
      installedFiles: stats.files,
      installed: stats.files > 0,
      complete: stats.bytes >= m.totalBytes,
    };
  });
  return {
    root,
    freeBytes: free,
    running,
    job: publicJob(job),
    models,
    at: now(),
  };
}
