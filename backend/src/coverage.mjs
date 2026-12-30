/**
 * Couverture RAG / manifeste d'ingestion (rapport 02) :
 * distinguer repertoire non charge, source absente du manifeste et recherche sans resultat.
 * Les tentatives adaptatives sont identifiees par (texte, moteur, profondeur) : une reformulation
 * ou un approfondissement n'est pas elimine comme un doublon.
 */

const normPath = (p) => String(p ?? '').replace(/\\/g, '/').replace(/\/+$/, '');

export function classifySource({ manifest, loadedDirs, source }) {
  const target = normPath(source);
  const entries = (Array.isArray(manifest) ? manifest : []).map(normPath);
  const dirs = (Array.isArray(loadedDirs) ? loadedDirs : []).map(normPath);
  const inManifest = entries.some((e) => e === target || e.endsWith(`/${target}`) || target.endsWith(`/${e}`));
  if (!inManifest) return { status: 'SOURCE_ABSENTE', source: target, manifestHas: false, loaded: false };
  const loaded = dirs.some((d) => !d || target === d || target.startsWith(`${d}/`));
  if (!loaded) return { status: 'REPERTOIRE_NON_CHARGE', source: target, manifestHas: true, loaded: false, loadedDirs: dirs };
  return { status: 'SOURCE_PRESENTE', source: target, manifestHas: true, loaded: true };
}

export function retrievalVerdict({ manifest, loadedDirs, source, hits }) {
  const cls = classifySource({ manifest, loadedDirs, source });
  // Accepte la liste des resultats ou leur nombre (outil rag_coverage).
  const n = Array.isArray(hits) ? hits.length : Math.max(0, Math.trunc(Number(hits)) || 0);
  if (cls.status !== 'SOURCE_PRESENTE') return { verdict: cls.status, ...cls, hits: n };
  return {
    verdict: n > 0 ? 'RESULTAT_TROUVE' : 'RECHERCHE_SANS_RESULTAT',
    ...cls,
    hits: n,
  };
}

const normText = (t) => String(t ?? '').toLowerCase().replace(/\s+/g, ' ').trim();

export function attemptKey({ text, engine, depth }) {
  return `${normText(engine)}|${Number(depth) || 0}|${normText(text)}`;
}

/** Elimine les doublons exacts (meme texte, meme moteur, meme profondeur). */
export function dedupeAttempts(attempts) {
  const seen = new Set();
  const kept = [];
  for (const a of Array.isArray(attempts) ? attempts : []) {
    const key = attemptKey(a);
    if (seen.has(key)) continue;
    seen.add(key);
    kept.push({ ...a, attemptKey: key });
  }
  return kept;
}

/**
 * Decide si une nouvelle tentative merite d'etre lancee.
 * Meme texte/moteur mais profondeur differente (ex. BM25 8 -> 20) est autorise.
 */
export function nextAttemptDecision(previous, candidate) {
  const key = attemptKey(candidate);
  const duplicate = (Array.isArray(previous) ? previous : []).some((p) => attemptKey(p) === key);
  if (duplicate) return { allowed: false, reason: 'tentative identique (texte, moteur, profondeur deja essayee)', key };
  return { allowed: true, reason: 'nouvelle tentative distincte', key };
}
