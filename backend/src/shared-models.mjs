/**
 * Modèles partagés MobiInfer (même disque /data, zéro copie).
 *
 * Le clone MobiInfer stocke ses poids (~31 Go) dans sa data privée :
 *   /data/user/0/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40
 * L'app Hexora (UID 10454) ne peut pas y accéder directement (DAC 700 + SELinux MCS
 * c196 vs c198 + namespace de montage par app qui masque /data/user/0 des autres apps).
 * Le backend Node tourne en root DANS le namespace global (BridgeService le lance avec
 * `nsenter -t 1 -m`), donc il ouvre ces fichiers directement en lecture, sans copie :
 * les deux apps partagent les mêmes fichiers sur le même disque.
 */
import fs from 'node:fs';
import path from 'node:path';

const DEFAULT_ROOTS = [
  '/data/user/0/com.hexora.harness/files/models',
  '/data/user/0/com.mobiinfer.demo.dev/files/models',
  '/data/user/0/com.mobiinfer.demo/files/models',
  // Dépôts utilisateur : y déposer un dossier <modele>/ avec models/*.gguf (+ experts-htp-tiled/...)
  '/sdcard/HexoraModels',
  '/sdcard/Download/HexoraModels',
];

export function sharedModelRoots() {
  const env = String(process.env.HEXORA_SHARED_MODELS || '')
    .split(':')
    .map((s) => s.trim())
    .filter(Boolean);
  return env.length ? env : DEFAULT_ROOTS;
}

function readlinkSafe(p) {
  try { return fs.readlinkSync(p); } catch { return null; }
}

/** Même namespace de montage que init (PID 1) = vision globale de /data/user/0. */
export function mountNamespaceInfo() {
  const self = readlinkSafe('/proc/self/ns/mnt');
  const init = readlinkSafe('/proc/1/ns/mnt');
  return { self, init, global: Boolean(self && init && self === init) };
}

function readGgufHeader(file) {
  try {
    const fd = fs.openSync(file, 'r');
    const b = Buffer.alloc(16);
    const n = fs.readSync(fd, b, 0, 16, 0);
    fs.closeSync(fd);
    if (n < 8) return { magic: '', version: 0, readable: false };
    const magic = b.subarray(0, 4).toString('latin1');
    const version = b.readUInt32LE(4);
    let tensorCount;
    if (n >= 16) {
      try { tensorCount = Number(b.readBigUInt64LE(8)); } catch { /* ignore */ }
    }
    return { magic, version, tensorCount, readable: magic === 'GGUF' };
  } catch (e) {
    return { magic: '', version: 0, readable: false, error: e.code || e.message };
  }
}

function walkStats(dir) {
  const acc = { files: 0, bytes: 0, dirs: 0, byTop: {} };
  const visit = (d) => {
    let entries;
    try { entries = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) { acc.dirs += 1; visit(p); continue; }
      if (!e.isFile()) continue;
      let st;
      try { st = fs.statSync(p); } catch { continue; }
      acc.files += 1;
      acc.bytes += st.size;
      const top = path.relative(baseDir, p).split(path.sep)[0];
      acc.byTop[top] = (acc.byTop[top] || 0) + st.size;
    }
  };
  const baseDir = dir;
  visit(dir);
  return acc;
}

function safeList(dir) {
  try { return fs.readdirSync(dir, { withFileTypes: true }); } catch { return []; }
}

function inspectModelDir(dir) {
  const modelsDir = path.join(dir, 'models');
  const expertsDir = path.join(dir, 'experts-htp-tiled');
  const sharedDir = path.join(dir, 'shared');

  const stats = walkStats(dir);

  const ggufs = [];
  for (const e of safeList(modelsDir)) {
    if (!e.isFile() || !/\.gguf$/i.test(e.name)) continue;
    const p = path.join(modelsDir, e.name);
    let bytes = 0;
    try { bytes = fs.statSync(p).size; } catch { /* ignore */ }
    ggufs.push({ name: e.name, bytes, ...readGgufHeader(p) });
  }
  ggufs.sort((a, b) => b.bytes - a.bytes);

  const layerBins = safeList(expertsDir)
    .filter((e) => e.isFile() && /^layer_\d+\.bin$/i.test(e.name));
  let expertsBytes = 0;
  for (const e of layerBins) {
    try { expertsBytes += fs.statSync(path.join(expertsDir, e.name)).size; } catch { /* ignore */ }
  }
  let firstLayerReadable = false;
  let firstLayerBytes = null;
  if (layerBins.length) {
    try {
      const fd = fs.openSync(path.join(expertsDir, layerBins[0].name), 'r');
      const probe = Buffer.alloc(8);
      firstLayerReadable = fs.readSync(fd, probe, 0, 8, 0) === 8;
      fs.closeSync(fd);
      if (firstLayerReadable) firstLayerBytes = probe.toString('hex');
    } catch { /* ignore */ }
  }

  let manifest = null;
  const manifestPath = path.join(expertsDir, 'manifest.json');
  try {
    const st = fs.statSync(manifestPath);
    const raw = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
    manifest = {
      bytes: st.size,
      schemaVersion: raw.schema_version,
      expertsKind: raw.experts_kind,
      layout: raw.layout,
      generatedAt: raw.generated_at,
      arch: raw.model?.arch,
      expertCount: raw.model?.expert_count,
      expertUsedCount: raw.model?.expert_used_count,
      entries: Array.isArray(raw.entries) ? raw.entries.length : undefined,
    };
  } catch { /* pas de manifeste lisible */ }

  const adapters = [];
  for (const e of safeList(sharedDir)) {
    if (!e.isFile()) continue;
    const p = path.join(sharedDir, e.name);
    try { adapters.push({ name: e.name, bytes: fs.statSync(p).size }); } catch { /* ignore */ }
  }

  let readme = '';
  try { readme = fs.readFileSync(path.join(dir, 'README.md'), 'utf8').slice(0, 900); } catch { /* ignore */ }

  return {
    id: path.basename(dir),
    path: dir,
    bytes: stats.bytes,
    files: stats.files,
    byTop: stats.byTop,
    ggufs,
    experts: {
      layers: layerBins.length,
      bytes: expertsBytes,
      firstLayerReadable,
      firstLayerBytes,
      manifest,
    },
    adapters,
    readme,
    readable: ggufs.some((g) => g.readable),
  };
}

function listFilesRecursive(dir, base = dir, out = []) {
  for (const e of safeList(dir)) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) { listFilesRecursive(p, base, out); continue; }
    if (!e.isFile()) continue;
    try { out.push({ name: path.relative(base, p), bytes: fs.statSync(p).size }); } catch { /* ignore */ }
  }
  return out;
}

function isModelDir(dir) {
  if (fs.existsSync(path.join(dir, 'models')) || fs.existsSync(path.join(dir, 'experts-htp-tiled'))) return true;
  return safeList(dir).some((e) => e.isFile() && /\.gguf$/i.test(e.name));
}

let sharedCache = { at: 0, data: null };

/** Sonde complète : roots candidats, modèles trouvés, lisibilité réelle (en-têtes GGUF). */
export function inspectSharedModels({ force = false } = {}) {
  if (!force && sharedCache.data && Date.now() - sharedCache.at < 5000) return sharedCache.data;
  const ns = mountNamespaceInfo();
  const roots = [];
  const models = [];
  const seen = new Set();
  for (const root of sharedModelRoots()) {
    let exists = false;
    let readable = false;
    let error = '';
    const extras = [];
    let entries = [];
    try {
      const st = fs.statSync(root);
      exists = st.isDirectory();
    } catch (e) {
      error = e.code || e.message;
    }
    if (exists) {
      try {
        fs.readdirSync(root);
        readable = true;
      } catch (e) {
        error = e.code || e.message;
      }
      entries = safeList(root).filter((e) => e.isDirectory()).map((e) => e.name);
      for (const name of entries) {
        const dir = path.join(root, name);
        if (seen.has(dir)) continue;
        seen.add(dir);
        if (!isModelDir(dir)) {
          // ex. shared/qwen4-residual-adapter/edit.safetensors : ressource annexe, pas un modele
          try { extras.push({ name, path: dir, bytes: walkStats(dir).bytes, files: listFilesRecursive(dir) }); } catch { /* ignore */ }
          continue;
        }
        try { models.push(inspectModelDir(dir)); } catch (e) {
          models.push({ id: name, path: dir, error: e.message, readable: false });
        }
      }
    }
    roots.push({ path: root, exists, readable, entries, extras, error });
  }
  const accessible = models.length > 0 && models.some((m) => m.readable);
  let hint = '';
  if (!accessible) {
    hint = ns.global
      ? 'Dossiers introuvables ou illisibles : vérifie que le clone MobiInfer est installé (com.mobiinfer.demo.dev).'
      : 'Le processus n\'est pas dans le namespace de montage global (nsenter -t 1 -m / su -mm requis) : /data/user/0 des autres apps est masqué.';
  }
  const result = {
    ok: accessible,
    accessible,
    mountNamespace: ns,
    roots,
    models,
    hint,
    note: 'Lecture directe root des poids du clone MobiInfer sur le même disque /data : aucune copie, aucun espace disque consommé.',
    at: Date.now(),
  };
  sharedCache = { at: Date.now(), data: result };
  return result;
}

export function clearSharedModelsCache() {
  sharedCache = { at: 0, data: null };
}

export function summarizeSharedModels(info = inspectSharedModels()) {
  if (!info.accessible) return info.hint || 'Modèles partagés MobiInfer inaccessibles.';
  return info.models.map((m) => {
    const gguf = m.ggufs?.[0];
    const gb = (m.bytes / (1024 ** 3)).toFixed(1);
    return `${m.id} (${gb} Go, ${m.files} fichiers${gguf ? `, ${gguf.name} GGUF v${gguf.version}` : ''}${m.experts?.layers ? `, ${m.experts.layers} couches experts` : ''})`;
  }).join(' ; ');
}
