/** Collecte d'un etat OP15 complet via adb (root si disponible) et execution de commandes terminal. */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const SCRIPT = [
  "echo '@@ID'", 'id',
  "echo '@@DEV'", 'getprop ro.product.model', 'getprop ro.product.device', 'getprop ro.build.version.release',
  'getprop ro.build.version.oplusrom', 'getprop ro.soc.model', 'getprop ro.board.platform', 'getprop ro.hardware.egl', 'getprop ro.hardware.vulkan',
  "echo '@@ROOT'", '(magisk -v 2>/dev/null || true)', 'getenforce', 'uname -r',
  "echo '@@MEM'", 'head -20 /proc/meminfo', 'cat /proc/swaps',
  "echo '@@LOAD'", 'cat /proc/loadavg', 'cat /proc/uptime',
  "echo '@@STAT'", 'head -1 /proc/stat', 'sleep 0.25', 'head -1 /proc/stat',
  "echo '@@CPU'",
  'for c in /sys/devices/system/cpu/cpu[0-9]*; do echo "core=$(basename $c) online=$(cat $c/online 2>/dev/null) freq=$(cat $c/cpufreq/scaling_cur_freq 2>/dev/null) min=$(cat $c/cpufreq/cpuinfo_min_freq 2>/dev/null) max=$(cat $c/cpufreq/cpuinfo_max_freq 2>/dev/null) policy=$(basename $(readlink $c/cpufreq 2>/dev/null) 2>/dev/null)"; done',
  "echo '@@GPU'", 'cat /sys/class/kgsl/kgsl-3d0/gpuclk 2>/dev/null', 'cat /sys/class/kgsl/kgsl-3d0/max_gpuclk 2>/dev/null', 'cat /sys/class/kgsl/kgsl-3d0/gpubusy 2>/dev/null', 'cat /sys/class/kgsl/kgsl-3d0/gpu_busy_percentage 2>/dev/null', 'cat /sys/class/kgsl/kgsl-3d0/temp 2>/dev/null', 'cat /sys/class/kgsl/kgsl-3d0/gpu_model 2>/dev/null; echo',
  "echo '@@NPU'", "getprop | grep -iE 'hexagon|npu|cdsp|adsp|fastrpc|htp' | head -20",
  "echo '@@DEVFREQ'", 'for d in /sys/class/devfreq/*; do echo "$(basename $d) cur=$(cat $d/cur_freq 2>/dev/null) max=$(cat $d/max_freq 2>/dev/null) load=$(cat $d/load 2>/dev/null)"; done',
  "echo '@@THERMAL'", 'for z in /sys/class/thermal/thermal_zone*; do echo "$(cat $z/type 2>/dev/null)=$(cat $z/temp 2>/dev/null)=$(cat $z/policy 2>/dev/null)"; done',
  "echo '@@BAT'", "dumpsys battery | grep -E 'level|status|temperature|voltage|scale|health'",
  // Dans l'espace de montage global, df peut nommer /data d'apres un montage lie (module Magisk) : ligne explicite.
  "echo '@@STO'", "df -k /data 2>/dev/null | awk 'NR==2 {$NF=\"/data\"; print}'", 'df -k 2>/dev/null',
  "echo '@@PROCS'", 'ps -A -o PID,RSS,NAME 2>/dev/null',
].join('\n');

function splitSections(raw) {
  const out = {};
  let cur = 'HEAD';
  for (const line of String(raw).split(/\r?\n/)) {
    const m = line.match(/^@@([A-Z]+)\s*$/);
    if (m) {
      cur = m[1];
      out[cur] = [];
      continue;
    }
    (out[cur] ||= []).push(line);
  }
  return out;
}

const num = (v) => {
  const n = Number(String(v ?? '').trim());
  return Number.isFinite(n) ? n : null;
};
const khzToMhz = (v) => {
  const n = num(v);
  return n == null ? null : Math.round(n / 1000);
};
const hzToMhz = (v) => {
  const n = num(v);
  if (n == null) return null;
  return n > 10_000_000 ? Math.round(n / 1_000_000) : Math.round(n / 1000);
};
const round1 = (n) => Math.round(n * 10) / 10;

export function parseOp15(raw, rootUsed) {
  const s = splitSections(raw);
  const lines = (k) => (s[k] || []).map((l) => l.trim()).filter(Boolean);
  const prop = (arr, prefix) => (arr || []).map((l) => l.trim()).filter((l) => l.startsWith(prefix)).map((l) => l.slice(prefix.length))[0] || '';

  // Device
  const dev = lines('DEV');
  const device = {
    model: dev[0] || '',
    device: dev[1] || '',
    android: dev[2] || '',
    rom: dev[3] || '',
    soc: dev[4] || dev[5] || '',
    platform: dev[5] || '',
    egl: dev[6] || '',
    vulkan: dev[7] || '',
  };

  // Root
  const rootLines = lines('ROOT');
  const idLine = lines('ID')[0] || '';
  const root = {
    available: /\buid=0\b/.test(idLine),
    usedForProbe: Boolean(rootUsed),
    id: idLine,
    magisk: rootLines[0] && !/not found|inaccessible/i.test(rootLines[0]) ? rootLines[0] : '',
    selinux: rootLines[1] || '',
    kernel: rootLines[2] || '',
  };

  // Memory
  const memMap = {};
  for (const l of lines('MEM')) {
    const m = l.match(/^(\w+):\s+(\d+)/);
    if (m) memMap[m[1]] = Number(m[2]);
  }
  const swapLine = (s.MEM || []).find((l) => l.startsWith('/'));
  const memTotal = memMap.MemTotal || 0;
  const memAvail = memMap.MemAvailable ?? memMap.MemFree ?? 0;
  const memUsed = Math.max(0, memTotal - memAvail);
  const memory = {
    totalKb: memTotal,
    availableKb: memAvail,
    usedKb: memUsed,
    usedPercent: memTotal ? round1((memUsed / memTotal) * 100) : 0,
    freeKb: memMap.MemFree || 0,
    buffersKb: memMap.Buffers || 0,
    cachedKb: memMap.Cached || 0,
    swapTotalKb: memMap.SwapTotal || 0,
    swapFreeKb: memMap.SwapFree || 0,
    zram: swapLine ? swapLine.replace(/\s+/g, ' ') : '',
  };

  // Load + uptime
  const loadParts = (lines('LOAD')[0] || '').split(/\s+/);
  const uptimeSec = num((lines('LOAD')[1] || '').split(/\s+/)[0]);
  const load = {
    l1: num(loadParts[0]) ?? 0,
    l5: num(loadParts[1]) ?? 0,
    l15: num(loadParts[2]) ?? 0,
    uptimeSec: uptimeSec ?? 0,
  };

  // CPU usage from 2 /proc/stat samples
  let cpuUsage = null;
  const statLines = lines('STAT');
  if (statLines.length >= 2) {
    const parse = (l) => l.split(/\s+/).slice(1, 9).map(Number).filter((n) => Number.isFinite(n));
    const a = parse(statLines[0]);
    const b = parse(statLines[statLines.length - 1]);
    if (a.length >= 4 && b.length >= 4) {
      const totalA = a.reduce((x, y) => x + y, 0);
      const totalB = b.reduce((x, y) => x + y, 0);
      const idleA = a[3] + (a[4] || 0);
      const idleB = b[3] + (b[4] || 0);
      const dt = totalB - totalA;
      const di = idleB - idleA;
      if (dt > 0) cpuUsage = round1(Math.max(0, Math.min(100, (1 - di / dt) * 100)));
    }
  }

  // CPU cores
  const cores = [];
  for (const l of lines('CPU')) {
    const kv = Object.fromEntries(l.split(/\s+/).map((p) => p.split('=')).filter((p) => p.length === 2));
    if (!kv.core) continue;
    cores.push({
      name: kv.core,
      online: kv.online !== '0',
      freqMhz: khzToMhz(kv.freq),
      minMhz: khzToMhz(kv.min),
      maxMhz: khzToMhz(kv.max),
      policy: kv.policy || '',
    });
  }
  const clusterMap = new Map();
  for (const c of cores) {
    const key = c.policy || 'cpu';
    if (!clusterMap.has(key)) clusterMap.set(key, { policy: key, cores: [], freqs: [], maxMhz: 0 });
    const cl = clusterMap.get(key);
    cl.cores.push(c.name);
    if (c.freqMhz) cl.freqs.push(c.freqMhz);
    cl.maxMhz = Math.max(cl.maxMhz, c.maxMhz || 0);
  }
  const clusters = [...clusterMap.values()].map((c) => ({
    policy: c.policy,
    cores: c.cores,
    avgMhz: c.freqs.length ? Math.round(c.freqs.reduce((a, b) => a + b, 0) / c.freqs.length) : 0,
    maxMhz: c.maxMhz,
  }));

  // GPU
  const gpuLines = lines('GPU');
  const gpuBusyParts = (gpuLines[2] || '').split(/\s+/).map(Number);
  let gpuBusy = null;
  if (gpuBusyParts.length >= 2 && Number.isFinite(gpuBusyParts[0]) && Number.isFinite(gpuBusyParts[1])) {
    const tot = gpuBusyParts[0] + gpuBusyParts[1];
    if (tot > 0) gpuBusy = round1((gpuBusyParts[0] / tot) * 100);
  }
  const gpuPctRaw = num((gpuLines[3] || '').replace('%', '').trim());
  if (gpuPctRaw != null) gpuBusy = round1(gpuPctRaw);
  const gpu = {
    model: /^Adreno/i.test(gpuLines[5] || '') ? gpuLines[5] : (gpuLines[5] || ''),
    freqMhz: hzToMhz(gpuLines[0]),
    maxMhz: hzToMhz(gpuLines[1]) || null,
    busyPercent: gpuBusy,
    tempC: (() => {
      const n = num(gpuLines[4]);
      if (n == null) return null;
      return n > 1000 ? round1(n / 1000) : round1(n);
    })(),
  };

  // NPU + devfreq
  const npuProps = lines('NPU').map((l) => l.replace(/\[|\]/g, '').replace(/:\s+/, ' = '));
  const devfreq = lines('DEVFREQ')
    .map((l) => {
      const name = l.split(/\s+/)[0];
      const cur = l.match(/cur=(\d+)/)?.[1];
      const max = l.match(/max=(\d+)/)?.[1];
      const load = l.match(/load=(\d+)/)?.[1];
      return {
        name,
        curMhz: cur ? Math.round(Number(cur) / (Number(cur) > 10_000_000 ? 1_000_000 : 1000)) : null,
        maxMhz: max ? Math.round(Number(max) / (Number(max) > 10_000_000 ? 1_000_000 : 1000)) : null,
        loadPercent: load && Number(load) <= 100 ? Number(load) : null,
      };
    })
    .filter((d) => d.name && (d.curMhz != null || d.maxMhz != null));
  const npuFreq = devfreq.filter((d) => /npu|cdsp|adsp|kgsl|gpu|ddr|bus|llcc|mem/i.test(d.name));
  const adspRunning = npuProps.some((p) => /vendor\.adsprpcd.*running/i.test(p));
  const cdspRunning = npuProps.some((p) => /vendor\.cdsprpcd.*running/i.test(p));
  const qspaNpu = npuProps.find((p) => /qspa\.npu/i.test(p));
  const arch = /sm8850/i.test(device.soc || device.platform || '') ? 'Hexagon HTP v81' : 'Hexagon';
  const summaryBits = [arch];
  if (qspaNpu) summaryBits.push(qspaNpu.split('=').pop().trim());
  if (cdspRunning || adspRunning) summaryBits.push([cdspRunning ? 'CDSP' : '', adspRunning ? 'ADSP' : ''].filter(Boolean).join('/') + ' actifs');
  const npu = {
    summary: summaryBits.join(' · '),
    props: npuProps.slice(0, 12),
    devfreq,
    relevant: npuFreq,
  };

  // Thermal
  const thermal = [];
  for (const l of lines('THERMAL')) {
    const parts = l.split('=');
    if (parts.length < 2) continue;
    const type = parts[0].trim();
    if (/trip/i.test(type)) continue; // zones de seuil (hw-trip) et non des temperatures reelles
    const rawTemp = num(parts[1]);
    if (!type || rawTemp == null || rawTemp === 0) continue;
    const tempC = rawTemp > 1000 ? round1(rawTemp / 1000) : round1(rawTemp);
    if (tempC < -40 || tempC > 150) continue;
    thermal.push({ type, tempC, policy: parts[2] || '' });
  }
  thermal.sort((a, b) => b.tempC - a.tempC);

  // Battery
  const batMap = {};
  for (const l of lines('BAT')) {
    const m = l.match(/^\s*([A-Za-z ]+):\s*(.+)$/);
    if (m) batMap[m[1].trim().toLowerCase()] = m[2].trim();
  }
  const batStatus = { 1: 'inconnu', 2: 'en charge', 3: 'déchargement', 4: 'non branché', 5: 'pleine' }[Number(batMap.status)] || batMap.status || '';
  const battery = {
    level: num(batMap.level),
    status: batStatus,
    tempC: batMap.temperature != null ? round1(Number(batMap.temperature) / 10) : null,
    voltageMv: num(batMap.voltage),
    health: batMap.health || '',
  };

  // Storage : /data + partitions systeme cles (df -k complet, pourcentages numeriques).
  const STORAGE_LABELS = {
    '/data': 'Données utilisateur',
    '/': 'Système (racine)',
    '/system': 'Système',
    '/system_ext': 'Extension système',
    '/product': 'Produit',
    '/vendor': 'Vendeur',
    '/vendor_dlkm': 'Modules vendeur',
    '/odm': 'ODM',
    '/my_product': 'My Product',
    '/my_stock': 'Apps préinstallées',
    '/my_heytap': 'HeyTap',
    '/my_preload': 'Préchargement',
    '/my_region': 'Région',
    '/my_company': 'My Company',
    '/my_carrier': 'Opérateur',
    '/my_bigball': 'BigBall',
    '/cache': 'Cache',
    '/metadata': 'Métadonnées',
  };
  const storage = [];
  const seenMounts = new Set();
  for (const l of lines('STO')) {
    const m = l.match(/^(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)%\s+(\S+)\s*$/);
    if (!m) continue;
    const fs = m[1];
    const totalKb = Number(m[2]);
    const usedKb = Number(m[3]);
    const availKb = Number(m[4]);
    const pct = Number(m[5]);
    const mount = m[6];
    if (!totalKb || !STORAGE_LABELS[mount] || seenMounts.has(mount)) continue;
    if (/^(tmpfs|overlay|devtmpfs|proc|sysfs)$/.test(fs)) continue;
    seenMounts.add(mount);
    storage.push({
      mount,
      label: STORAGE_LABELS[mount],
      fs,
      totalKb,
      usedKb,
      availKb,
      usedPercent: Number.isFinite(pct) ? pct : round1((usedKb / totalKb) * 100),
      readOnly: mount !== '/data',
    });
  }
  // /data d'abord, puis les partitions dans l'ordre de la carte
  const order = Object.keys(STORAGE_LABELS);
  storage.sort((a, b) => {
    if (a.mount === '/data') return -1;
    if (b.mount === '/data') return 1;
    return order.indexOf(a.mount) - order.indexOf(b.mount);
  });

  // Consommateurs de RAM (RSS par processus, tries decroissant)
  const processes = [];
  for (const l of lines('PROCS')) {
    const m = l.match(/^(\d+)\s+(\d+)\s+(.+)$/);
    if (!m) continue;
    const pid = Number(m[1]);
    const rssKb = Number(m[2]);
    const name = m[3].trim();
    if (!pid || pid === 1 || rssKb <= 0) continue;
    processes.push({ pid, rssKb, rssMb: round1(rssKb / 1024), name });
  }
  processes.sort((a, b) => b.rssKb - a.rssKb);
  const topProcesses = processes.slice(0, 8);

  const temps = thermal.map((t) => t.tempC);
  return {
    collectedAt: Date.now(),
    rootUsed: Boolean(rootUsed),
    processes: topProcesses,
    device,
    root,
    load,
    cpu: { usagePercent: cpuUsage, cores, clusters },
    gpu,
    npu,
    memory,
    thermal,
    maxTempC: temps.length ? Math.max(...temps) : null,
    battery,
    storage,
  };
}

export async function collectOp15Status(adb) {
  const avail = await adb.available();
  if (!avail.ok) throw new Error(avail.reason || 'appareil indisponible');
  // Le script est pousse tel quel sur l'appareil : evite tout probleme de guillemets imbriques
  // dans `su -c` et permet une execution root fiable (sinon repli shell non root).
  const localScript = path.join(os.tmpdir(), `hexora_op15_${process.pid}.sh`);
  const remoteScript = '/data/local/tmp/hexora_op15_probe.sh';
  fs.writeFileSync(localScript, `${SCRIPT}\n`, 'utf8');
  await adb.run(['push', localScript, remoteScript], { timeout: 8000 }).catch(() => {});
  let rootUsed = false;
  let raw = '';
  try {
    const out = await adb.rootShell(`sh ${remoteScript}`, { timeout: 20000 });
    const idLine = (out.match(/@@ID\s*\r?\n([^\r\n]*)/) || [])[1] || '';
    if (/\buid=0\b/.test(idLine)) {
      raw = out;
      rootUsed = true;
    }
  } catch {
    raw = '';
  }
  if (!raw) {
    raw = await adb.shell(`sh ${remoteScript}`);
    rootUsed = false;
  }
  return parseOp15(raw, rootUsed);
}

/** Arrete une application identifiee par son processus (force-stop du package, jamais de kill systeme brut). */
export async function killProcess(adb, pid, name) {
  const n = Number(pid);
  if (!Number.isInteger(n) || n <= 1) throw new Error('PID invalide');
  const base = String(name || '').split(':')[0].trim();
  if (!/^[A-Za-z0-9_.]+$/.test(base) || !base.includes('.')) {
    throw new Error('processus systeme/natif : arret refuse depuis le tableau de bord');
  }
  const installed = await adb.installedPackages();
  if (!installed.includes(base)) {
    throw new Error(`package ${base} introuvable (processus non applicatif)`);
  }
  await adb.shell(`am force-stop ${base}`);
  return { ok: true, killed: base, pid: n, message: `Application ${base} arretee (force-stop).` };
}

export async function runTerminal(adb, cmd, useRoot = false) {
  const clean = String(cmd || '').trim();
  if (!clean) throw new Error('commande vide');
  if (clean.length > 2000) throw new Error('commande trop longue (max 2000)');
  const started = Date.now();
  let output;
  if (useRoot) {
    output = await adb.rootShell(clean, { timeout: 20000 });
  } else {
    output = await (adb.userShell ? adb.userShell(clean) : adb.shell(clean));
  }
  return { ok: true, output: String(output ?? '').slice(0, 16000), durationMs: Date.now() - started, root: Boolean(useRoot) };
}
