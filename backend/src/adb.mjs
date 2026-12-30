import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import fs from 'node:fs';

const execFileAsync = promisify(execFile);

/** Resout l'adb le plus fiable : ADB explicite, sinon platform-tools recent sur Windows, sinon PATH.
 * Evite le conflit de versions (ex: C:\Android\adb.exe v32 vs platform-tools v41 qui tuent
 * mutuellement le daemon adb). */
export function resolveAdb(explicit) {
  if (explicit) return explicit;
  if (process.env.ADB) return process.env.ADB;
  if (process.platform === 'win32') {
    const preferred = 'C:\\Program Files\\platform-tools\\adb.exe';
    if (fs.existsSync(preferred)) return preferred;
  }
  return 'adb';
}

/** Pont adb minimal : appareils, shell, parsing de l'arbre uiautomator (principe Droidrun / Mobile MCP). */
export class Adb {
  constructor({ adb, deviceId = process.env.DEVICE_ID || '' } = {}) {
    this.adb = resolveAdb(adb);
    this.deviceId = deviceId;
    // Mode embarque dans l'app Android : pas d'adb sur le telephone, tout passe par le pont natif
    // loopback 8790 de BridgeService (root su local, screencap, ecriture root).
    this.bridge = process.env.HEXORA_DEVICE_BRIDGE === '1' ? (process.env.NATIVE_BRIDGE_URL || 'http://127.0.0.1:8790').replace(/\/+$/, '') : '';
  }

  bridgeToken() {
    return process.env.NATIVE_BRIDGE_TOKEN || '';
  }

  async bridgePost(path, body, timeoutMs = 20000) {
    const headers = { 'Content-Type': 'application/json' };
    const tok = this.bridgeToken();
    if (tok) headers['X-Hexora-Token'] = tok;
    const r = await fetch(`${this.bridge}${path}`, {
      method: 'POST',
      headers,
      body: JSON.stringify(body || {}),
      signal: AbortSignal.timeout(timeoutMs),
    });
    const t = await r.text();
    if (!r.ok) throw new Error(`pont natif HTTP ${r.status} : ${t.slice(0, 200)}`);
    return t;
  }

  /** Commande root via le pont. Le pont repond HTTP 200 meme si su n'a rien execute : le detecter ici. */
  async bridgeExec(cmd, timeoutMs) {
    const out = await this.bridgePost('/root/exec', { cmd: String(cmd) }, timeoutMs);
    if (/^(Erreur su :|Commande interrompue)/.test(out)) throw new Error(out.slice(0, 300));
    return out;
  }

  /** Ecriture root via le pont : succes seulement si le fichier est liste (ls -l), sinon exception. */
  async bridgeWrite(remotePath, contentBase64, timeoutMs) {
    const out = await this.bridgePost('/root/write', { path: String(remotePath), contentBase64 }, timeoutMs);
    if (!/^-[rwxsStT-]{9}/.test(out.trim())) throw new Error(`ecriture refusee : ${out.slice(0, 300)}`);
    return out;
  }

  async bridgeHealth() {
    try {
      const headers = {};
      const tok = this.bridgeToken();
      if (tok) headers['X-Hexora-Token'] = tok;
      const r = await fetch(`${this.bridge}/health`, { headers, signal: AbortSignal.timeout(1500) });
      return r.ok;
    } catch {
      return false;
    }
  }

  args(list) {
    return this.deviceId ? ['-s', this.deviceId, ...list] : list;
  }

  async run(list, { timeout = 15000, binary = false } = {}) {
    if (this.bridge) {
      if (list[0] === 'shell') {
        return await this.bridgeExec(list.slice(1).join(' '), timeout);
      }
      if (list[0] === 'exec-out' && list[1] === 'cat') {
        return await this.bridgeExec(`cat ${list[2]}`, timeout);
      }
      if (list[0] === 'exec-out' && list[1] === 'screencap') {
        const h = {};
        const tok = this.bridgeToken();
        if (tok) h['X-Hexora-Token'] = tok;
        const r = await fetch(`${this.bridge}/screen/frame`, { headers: h, signal: AbortSignal.timeout(timeout) });
        const ab = await r.arrayBuffer();
        return Buffer.from(ab);
      }
      if (list[0] === 'push') {
        const content = fs.readFileSync(list[1]);
        await this.bridgeWrite(list[2], content.toString('base64'), timeout);
        return '';
      }
      return '';
    }
    const { stdout } = await execFileAsync(this.adb, this.args(list), {
      timeout,
      maxBuffer: 16 * 1024 * 1024,
      encoding: binary ? 'buffer' : 'utf8',
    });
    return stdout;
  }

  async devices() {
    if (this.bridge) return (await this.bridgeHealth()) ? ['hexora-local'] : [];
    try {
      const out = await this.run(['devices'], { timeout: 5000 });
      return out
        .split(/\r?\n/)
        .slice(1)
        .map((l) => l.trim().split(/\s+/))
        .filter((p) => p.length >= 2 && p[1] === 'device')
        .map((p) => p[0]);
    } catch {
      return [];
    }
  }

  async available() {
    if (this.bridge) {
      const ok = await this.bridgeHealth();
      return ok ? { ok: true, reason: '' } : { ok: false, reason: 'pont natif Hexora (8790) injoignable' };
    }
    const devices = await this.devices();
    if (!devices.length) return { ok: false, reason: 'aucun appareil adb connecte' };
    if (this.deviceId && !devices.includes(this.deviceId)) {
      return { ok: false, reason: `appareil ${this.deviceId} introuvable (${devices.join(', ')})` };
    }
    return { ok: true, reason: '' };
  }

  shell(cmd) {
    if (this.bridge) return this.bridgeExec(cmd, 15000);
    return this.run(['shell', cmd]);
  }

  /** Commande reellement non root (uid 2000 shell) : le pont local execute tout en uid 0 par defaut. */
  userShell(cmd) {
    if (this.bridge) return this.bridgeExec(`su 2000 -c ${shq(String(cmd))}`, 15000);
    return this.run(['shell', cmd]);
  }

  /** Execute une commande en root (uid 0) sur le telephone via su (Magisk). */
  rootShell(cmd, { timeout = 20000 } = {}) {
    if (this.bridge) return this.bridgeExec(cmd, timeout + 5000);
    return this.run(['shell', `su -c ${shq(String(cmd))}`], { timeout });
  }

  /** Ecrit un fichier distant (push adb ou /root/write via pont natif). */
  async writeRemoteFile(remotePath, content) {
    if (this.bridge) {
      await this.bridgeWrite(remotePath, Buffer.from(String(content), 'utf8').toString('base64'), 15000);
      return 'ok';
    }
    const tmp = `/tmp/hexora_push_${Date.now()}.tmp`;
    fs.writeFileSync(tmp, String(content));
    try {
      await this.run(['push', tmp, remotePath], { timeout: 10000 });
    } finally {
      try { fs.unlinkSync(tmp); } catch { /* ignore */ }
    }
    return 'ok';
  }

  async rootAvailable() {
    try {
      const out = await this.rootShell('id', { timeout: 6000 });
      return /\buid=0\b/.test(out);
    } catch {
      return false;
    }
  }

  async hasPackage(pkg) {
    try {
      const out = await this.shell(`pm list packages ${String(pkg).replace(/[^A-Za-z0-9._]/g, '')}`);
      return out.split(/\r?\n/).some((l) => l.trim() === `package:${pkg}`);
    } catch {
      return false;
    }
  }

  /** Liste des packages installes contenant un filtre (cote PC, sans pipe shell). */
  async installedPackages() {
    try {
      const out = await this.shell('pm list packages');
      return out.split(/\r?\n/).map((l) => l.replace(/^package:/, '').trim()).filter(Boolean);
    } catch {
      return [];
    }
  }

  async screencap() {
    const headers = {};
    const tok = this.bridgeToken();
    if (tok) headers['X-Hexora-Token'] = tok;
    if (this.bridge) {
      const r = await fetch(`${this.bridge}/screen/frame`, { headers, signal: AbortSignal.timeout(15000) });
      if (!r.ok) throw new Error(`capture HTTP ${r.status}`);
      return Buffer.from(await r.arrayBuffer());
    }
    return this.run(['exec-out', 'screencap', '-p'], { binary: true, timeout: 20000 });
  }

  /** Arbre d'accessibilite simplifie : [{index,text,desc,id,clickable,bounds,center}] */
  async uiTree() {
    // Supprime l'ancien arbre : si le dump echoue, ne jamais relire un ecran perime.
    await this.run(['shell', 'rm -f /sdcard/hexora_ui.xml; uiautomator dump /sdcard/hexora_ui.xml'], { timeout: 15000 }).catch(() => '');
    const xml = await this.run(['exec-out', 'cat', '/sdcard/hexora_ui.xml'], { timeout: 15000 });
    const nodes = [];
    const re = /<node\b([^>]*)\/?>/g;
    let m;
    while ((m = re.exec(xml))) {
      const attrs = m[1];
      const get = (name) => {
        const mm = attrs.match(new RegExp(`${name}="([^"]*)"`));
        return mm ? decodeXml(mm[1]) : '';
      };
      const text = get('text');
      const desc = get('content-desc');
      const id = get('resource-id');
      const clickable = get('clickable') === 'true';
      const bounds = get('bounds');
      if (!text && !desc && !id && !clickable) continue;
      const b = bounds.match(/\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]/);
      const rect = b ? [Number(b[1]), Number(b[2]), Number(b[3]), Number(b[4])] : [0, 0, 0, 0];
      nodes.push({
        index: nodes.length,
        text,
        desc,
        id,
        clickable,
        bounds: rect,
        center: [Math.round((rect[0] + rect[2]) / 2), Math.round((rect[1] + rect[3]) / 2)],
      });
    }
    return nodes;
  }

  async findByText(query) {
    const q = String(query || '').toLowerCase();
    if (!q) return null;
    const nodes = await this.uiTree();
    return (
      nodes.find((n) => n.text.toLowerCase() === q) ||
      nodes.find((n) => n.desc.toLowerCase() === q) ||
      nodes.find((n) => n.id.toLowerCase() === q) ||
      nodes.find((n) => n.text.toLowerCase().includes(q) || n.desc.toLowerCase().includes(q))
    );
  }

  tap(x, y) {
    return this.shell(`input tap ${Math.round(x)} ${Math.round(y)}`);
  }

  inputText(text) {
    const escaped = String(text).replace(/ /g, '%s').replace(/(["\\$`])/g, '\\$1');
    return this.shell(`input text "${escaped}"`);
  }

  key(name) {
    const map = { back: 4, home: 3, enter: 66, tab: 61, delete: 67, escape: 111, up: 19, down: 20, left: 21, right: 22, recent: 187 };
    const keycode = /^\d+$/.test(String(name)) ? Number(name) : map[String(name).toLowerCase()];
    if (!code(keycode)) return Promise.reject(new Error(`touche inconnue : ${name}`));
    return this.shell(`input keyevent ${keycode}`);
  }

  launch(pkg) {
    const clean = String(pkg).replace(/[^A-Za-z0-9._]/g, '');
    if (!clean) return Promise.reject(new Error('package invalide'));
    return this.shell(`monkey -p ${clean} -c android.intent.category.LAUNCHER 1`);
  }

  swipe(x1, y1, x2, y2, durationMs = 300) {
    return this.shell(`input swipe ${Math.round(x1)} ${Math.round(y1)} ${Math.round(x2)} ${Math.round(y2)} ${Math.max(50, Math.round(durationMs))}`);
  }

  longPress(x, y, durationMs = 800) {
    return this.shell(`input swipe ${Math.round(x)} ${Math.round(y)} ${Math.round(x)} ${Math.round(y)} ${Math.max(400, Math.round(durationMs))}`);
  }

  async foreground() {
    const out = await this.shell('dumpsys activity activities');
    const m = out.match(/(?:topResumedActivity|mResumedActivity|ResumedActivity)[=:]\s*ActivityRecord\{\S+\s+\S+\s+([^\s}]+)/);
    if (m) return m[1];
    const m2 = out.match(/topResumedActivity=.*?([A-Za-z0-9_.]+\/[A-Za-z0-9_.$]+)/);
    return m2 ? m2[1] : 'inconnu';
  }

  async packages({ thirdPartyOnly = false } = {}) {
    const out = await this.shell(`pm list packages${thirdPartyOnly ? ' -3' : ''}`);
    return out.split(/\r?\n/).map((l) => l.replace(/^package:/, '').trim()).filter(Boolean).sort();
  }

  async clipboardGet() {
    if (this.bridge) {
      try {
        return (await this.bridgePost('/oem/clipboard/get', {}, 8000)).trim();
      } catch (e) {
        return `presse-papiers indisponible : ${e.message}`;
      }
    }
    return (await this.shell('cmd clipboard get-primary-clip')).trim();
  }

  async clipboardSet(text) {
    if (this.bridge) return this.bridgePost('/oem/clipboard/set', { text: String(text) }, 8000);
    return this.shell(`cmd clipboard set-primary-clip ${shq(text)}`);
  }

  logcat(lines = 80, tagFilter = '') {
    const clean = String(tagFilter).replace(/[^A-Za-z0-9_.:*| -]/g, '');
    return this.shell(`logcat -d -t ${Math.max(1, Math.min(500, Number(lines) || 80))}${clean ? ` -s ${clean}` : ''}`);
  }

  crashLog() {
    return this.shell('logcat -d -b crash -t 120');
  }

  async deviceInfo() {
    const out = await this.shell('getprop ro.product.model; getprop ro.product.manufacturer; getprop ro.build.version.release; getprop ro.build.version.sdk; getprop ro.soc.model; wm size; wm density');
    return out.trim();
  }

  async hardware() {
    const cmds = [
      'cat /proc/meminfo | head -5',
      'cat /proc/loadavg',
      'dumpsys battery | grep -E "level|status|temperature|voltage"',
      'for z in /sys/class/thermal/thermal_zone*/temp; do echo "$z=$(cat $z 2>/dev/null)"; done | head -12',
    ];
    const out = await this.shell(cmds.join('; echo ---; '));
    return out.trim();
  }

  listFiles(path) {
    return this.shell(`ls -la ${shq(path)}`);
  }

  readFile(path, maxBytes = 6000) {
    const n = Math.max(100, Math.min(60000, Number(maxBytes) || 6000));
    return this.shell(`head -c ${n} ${shq(path)}`);
  }

  async writeFile(remotePath, content, localTmpFile) {
    const fs = await import('node:fs');
    fs.writeFileSync(localTmpFile, String(content), 'utf8');
    return this.run(['push', localTmpFile, remotePath], { timeout: 20000 });
  }

  contentQuery(uri) {
    const clean = String(uri).replace(/['"\\]/g, '');
    return this.shell(`content query --uri ${shq(clean)}`);
  }

  openUrl(url) {
    const u = String(url);
    if (!/^https?:\/\//i.test(u)) return Promise.reject(new Error('URL http(s) requise'));
    return this.shell(`am start -a android.intent.action.VIEW -d ${shq(u)}`);
  }
}

function shq(s) {
  return `'${String(s).replace(/'/g, `'\\''`)}'`;
}

function code(v) {
  return Number.isInteger(v);
}

function decodeXml(s) {
  return s
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&#10;/g, '\n')
    .replace(/&amp;/g, '&');
}
