/**
 * Analyse memoire CPH2747 (doc 05 + audit 16.2) : echantillons a horloge commune,
 * PID separes (app / Node), PSS, MemAvailable, zram, thermique par capteur.
 * Une hausse persistante apres dechargement se juge sur la pente entre cycles, pas sur un pic.
 */

export function computeSlope(values) {
  const arr = (Array.isArray(values) ? values : []).filter((v) => Number.isFinite(v));
  if (arr.length < 2) return 0;
  return (arr[arr.length - 1] - arr[0]) / (arr.length - 1);
}

export function extractSample(raw) {
  const s = raw && typeof raw === 'object' ? raw : {};
  const node = Array.isArray(s.node_processes) && s.node_processes.length
    ? s.node_processes.reduce((n, p) => n + (Number(p.pss_kb) || 0), 0)
    : null;
  const zones = Array.isArray(s.thermal_zones) ? s.thermal_zones : [];
  return {
    time_ms: Number(s.time_ms) || 0,
    pid: s.pid ?? null,
    app_pss_kb: Number.isFinite(Number(s.pss_kb)) ? Number(s.pss_kb) : null,
    app_rss_kb: Number.isFinite(Number(s.vm_rss_kb)) ? Number(s.vm_rss_kb) : null,
    node_pids: Array.isArray(s.node_processes) ? s.node_processes.map((p) => p.pid) : [],
    node_pss_kb: node,
    mem_available_kb: Number.isFinite(Number(s.mem_available_kb)) ? Number(s.mem_available_kb) : null,
    zram_used_bytes: Number.isFinite(Number(s.zram?.zram_mem_used_bytes))
      ? Number(s.zram.zram_mem_used_bytes)
      : (Number.isFinite(Number(s.zram?.zram_used_kb)) ? Number(s.zram.zram_used_kb) * 1024 : null),
    battery_temp_c: Number.isFinite(Number(s.battery_temp_c)) ? Number(s.battery_temp_c) : null,
    thermal_status: Number.isFinite(Number(s.thermal_status)) ? Number(s.thermal_status) : null,
    max_zone_temp_c: zones.length ? Math.max(...zones.map((z) => Number(z.temp_c)).filter(Number.isFinite)) : null,
    contexts: Number.isFinite(Number(s.contexts)) ? Number(s.contexts) : null,
  };
}

/**
 * cycles: [{ pre, loaded, warm, peak, afterUnload, after30s, after120s }] (echantillons bruts ou extraits).
 * Retourne moyenne/mediane et pente de retention du PSS app + Node apres dechargement.
 */
export function analyzeCycles(cycles, opts = {}) {
  const list = (Array.isArray(cycles) ? cycles : []).map((c) => {
    const out = {};
    for (const [k, v] of Object.entries(c || {})) out[k] = v && typeof v === 'object' && !('pss_kb' in v) && 'app_pss_kb' in v ? v : (v ? extractSample(v) : null);
    return out;
  });
  const stagePss = (stage) => list.map((c) => c[stage]?.app_pss_kb).filter(Number.isFinite);
  const stageTotal = (stage) => list.map((c) => {
    const s = c[stage];
    if (!s) return null;
    const total = (Number(s.app_pss_kb) || 0) + (Number(s.node_pss_kb) || 0);
    return Number.isFinite(total) && (s.app_pss_kb !== null || s.node_pss_kb !== null) ? total : null;
  }).filter(Number.isFinite);
  const med = (arr) => {
    if (!arr.length) return null;
    const s = [...arr].sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
  };
  const slopeApp = computeSlope(stagePss('afterUnload'));
  const slopeTotal = computeSlope(stageTotal('afterUnload'));
  const thresholdKb = Number(opts.retentionThresholdKb) > 0 ? Number(opts.retentionThresholdKb) : 4096;
  const verdict = 'indetermine';
  return {
    cycles: list.length,
    app_pss_kb: {
      pre: { median: med(stagePss('pre')), n: stagePss('pre').length },
      loaded: { median: med(stagePss('loaded')), n: stagePss('loaded').length },
      warm: { median: med(stagePss('warm')), n: stagePss('warm').length },
      peak: { median: med(stagePss('peak')), n: stagePss('peak').length },
      afterUnload: { median: med(stagePss('afterUnload')), slopeKbPerCycle: slopeApp, n: stagePss('afterUnload').length },
      after120s: { median: med(stagePss('after120s')), slopeKbPerCycle: computeSlope(stagePss('after120s')), n: stagePss('after120s').length },
    },
    total_pss_kb_afterUnload: { median: med(stageTotal('afterUnload')), slopeKbPerCycle: slopeTotal, n: stageTotal('afterUnload').length },
    verdict,
    retentionSuspected: list.length >= 3 && (slopeApp > thresholdKb || slopeTotal > thresholdKb),
    note: 'Un pic pendant la chauffe ne prouve pas une fuite ; seul un depart persistant apres dechargement (pente sur cycles) justifie une analyse.',
  };
}
