/**
 * Memoire locale structuree (inspiree de LongMemEval 2410.10813 et du rapport 02) :
 * - faits horodates avec provenance (source, session) et supersession explicite ;
 * - vue active (le fait le plus recent remplace l'ancien, l'ancien reste conserve) ;
 * - recherche temporelle (as_of) et abstention quand aucune preuve ne permet de conclure ;
 * - registre de preuves separe (hypotheses, validite, contradictions).
 */

const normalize = (s) =>
  String(s ?? '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim();

const normKey = (s) => normalize(s).replace(/[^a-z0-9:_-]+/g, '_').replace(/^_+|_+$/g, '');

const STOP = new Set([
  'le', 'la', 'les', 'un', 'une', 'des', 'de', 'du', 'au', 'aux', 'et', 'ou', 'que', 'qui', 'quoi',
  'je', 'tu', 'il', 'elle', 'on', 'nous', 'vous', 'ils', 'elles', 'mon', 'ma', 'mes', 'ton', 'ta',
  'tes', 'son', 'sa', 'ses', 'ce', 'cet', 'cette', 'ces', 'est', 'sont', 'etre', 'ai', 'as', 'a',
  'dans', 'sur', 'pour', 'avec', 'sans', 'par', 'en', 'y', 'ne', 'pas', 'plus', 'moins', 'the',
  'is', 'are', 'of', 'to', 'in', 'and', 'for', 'with', 'my', 'i', 'a', 'an', 'on', 'at',
]);

export function memoryTokens(text) {
  return normalize(text)
    .split(/[^a-z0-9]+/)
    .filter((w) => w.length > 1 && !STOP.has(w));
}

/** Devine un fait structure simple (sujet, predicat, valeur) a partir d'une phrase. */
export function inferFact(text) {
  const raw = String(text ?? '').trim();
  const t = normalize(raw);
  let m;
  if ((m = t.match(/^(?:je m'appelle|mon nom est)\s+(.+)$/))) {
    return { subject: 'user', predicate: 'nom', value: m[1].trim(), key: 'user:nom' };
  }
  if ((m = t.match(/^(?:j'?habite|je vis|je reside)\s+(?:a |au |aux |en |dans )?(.+)$/))) {
    return { subject: 'user', predicate: 'habite', value: m[1].trim(), key: 'user:habite' };
  }
  if ((m = t.match(/^je\s+(prefere|aime|adore|deteste|evite|veux|souhaite)\s+(.+)$/))) {
    const predicate = m[1];
    return { subject: 'user', predicate, value: m[2].trim(), key: `user:${predicate}` };
  }
  if ((m = t.match(/^(?:je travaille|je bosse)\s+(?:a |au |aux |en |dans |chez )?(.+)$/))) {
    return { subject: 'user', predicate: 'travaille', value: m[1].trim(), key: 'user:travaille' };
  }
  if ((m = t.match(/^(?:mon|ma)\s+([a-z]+)\s+(?:est|sont)\s+(.+)$/))) {
    return { subject: 'user', predicate: m[1], value: m[2].trim(), key: `user:${m[1]}` };
  }
  if ((m = t.match(/^je suis\s+(.+)$/))) {
    return { subject: 'user', predicate: 'profil', value: m[1].trim(), key: 'user:profil' };
  }
  return { subject: 'user', predicate: null, value: null, key: null };
}

function nextId(prefix, items) {
  const base = `${prefix}_${Date.now().toString(36)}`;
  let id = base;
  let n = 1;
  const used = new Set(items.map((x) => x && x.id));
  while (used.has(id)) id = `${base}_${n++}`;
  return id;
}

function toTime(value, fallback) {
  if (value === undefined || value === null || value === '') return fallback;
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  const parsed = Date.parse(String(value));
  return Number.isFinite(parsed) ? parsed : fallback;
}

/** Normalise les anciennes entrees (id, text, source, createdAt) sans les modifier sur disque. */
export function normalizeMemoryItems(items) {
  if (!Array.isArray(items)) return [];
  return items
    .filter((x) => x && typeof x === 'object' && typeof x.text === 'string')
    .map((x) => {
      const inferred = !x.key ? inferFact(x.text) : null;
      return {
        ...x,
        id: x.id || `m_${x.createdAt || Date.now()}`,
        kind: x.kind || 'fact',
        key: x.key || inferred?.key || null,
        subject: x.subject ?? inferred?.subject ?? 'user',
        predicate: x.predicate ?? inferred?.predicate ?? null,
        value: x.value ?? inferred?.value ?? null,
        active: x.active !== false && !x.supersededBy,
        validFrom: Number.isFinite(x.validFrom) ? x.validFrom : (Number.isFinite(x.createdAt) ? x.createdAt : 0),
        validTo: Number.isFinite(x.validTo) ? x.validTo : null,
        supersedes: x.supersedes || null,
        supersededBy: x.supersededBy || null,
        source: x.source || 'inconnu',
        createdAt: x.createdAt || x.validFrom || Date.now(),
      };
    });
}

/**
 * Ajoute un souvenir. Si une cle (explicite ou deduite) existe deja dans la vue active,
 * l'ancien fait est marque remplace (conserve pour l'historique) et le nouveau devient actif.
 */
export function addMemory(store, input = {}) {
  const text = String(input.text ?? '').trim();
  if (!text) throw new Error('texte de souvenir vide');
  const items = normalizeMemoryItems(store.read('memory', []));
  const now = Date.now();
  const inferred = inferFact(text);
  const subject = String(input.subject ?? inferred.subject ?? 'user').trim() || 'user';
  const predicate = String(input.predicate ?? inferred.predicate ?? '').trim() || null;
  const value = input.value !== undefined ? String(input.value) : (inferred.value ?? null);
  const rawKey = input.key ?? (predicate ? `${subject}:${predicate}` : inferred.key);
  const key = rawKey ? normKey(rawKey) : null;
  const validFrom = toTime(input.validFrom ?? input.valid_from, now);
  const targetKey = key || null;
  const rec = {
    id: nextId('m', items),
    text,
    kind: String(input.kind || 'fact').toLowerCase(),
    key,
    subject,
    predicate,
    value,
    source: String(input.source || 'utilisateur'),
    sessionId: input.sessionId ? String(input.sessionId) : null,
    confidence: input.confidence !== undefined ? Number(input.confidence) : 1,
    createdAt: now,
    validFrom,
    validTo: null,
    active: true,
    supersedes: null,
    supersededBy: null,
  };
  if (targetKey) {
    for (const old of items) {
      const oldKey = old.key || inferFact(old.text).key;
      if (oldKey === targetKey && old.active !== false && !old.supersededBy) {
        old.active = false;
        old.validTo = validFrom;
        old.supersededBy = rec.id;
        rec.supersedes = old.id;
        break;
      }
    }
  }
  items.push(rec);
  store.write('memory', items);
  return rec;
}

export function activeMemory(items, asOf) {
  const arr = normalizeMemoryItems(items);
  const at = asOf === undefined || asOf === null ? null : toTime(asOf, null);
  if (at === null) return arr.filter((x) => x.active !== false && !x.supersededBy);
  // Vue a une date passe : un fait remplace plus tard reste valide pendant sa periode [validFrom, validTo).
  return arr.filter((x) => x.validFrom <= at && (x.validTo === null || at < x.validTo));
}

export function memoryCoverage(items) {
  const arr = normalizeMemoryItems(items);
  return {
    total: arr.length,
    active: arr.filter((x) => x.active !== false && !x.supersededBy).length,
    superseded: arr.filter((x) => x.supersededBy).length,
  };
}

/** Recherche lexicale avec option temporelle et historique. */
export function searchMemory(items, query, opts = {}) {
  const arr = normalizeMemoryItems(items);
  const includeHistory = opts.includeHistory === true || opts.include_history === true;
  const asOf = opts.asOf ?? opts.as_of;
  let pool = arr;
  if (!includeHistory) {
    if (asOf !== undefined && asOf !== null && asOf !== '') pool = activeMemory(arr, asOf);
    else pool = arr.filter((x) => x.active !== false && !x.supersededBy);
  }
  if (opts.kind) pool = pool.filter((x) => x.kind === String(opts.kind).toLowerCase());
  const qNorm = normalize(query);
  if (!qNorm) return [];
  const words = memoryTokens(query);
  const qEscaped = qNorm;
  return pool
    .map((item) => {
      const hay = normalize(`${item.text} ${item.key || ''} ${item.value || ''} ${item.kind || ''}`);
      let score = words.reduce((n, w) => n + (hay.includes(w) ? 1 : 0), 0);
      if (qEscaped && hay.includes(qEscaped)) score += 2;
      if (item.key && normalize(item.key).includes(qEscaped)) score += 2;
      return { item, score };
    })
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || (b.item.validFrom || 0) - (a.item.validFrom || 0))
    .map((x) => x.item);
}

export function formatMemoryHits(hits, opts = {}) {
  const arr = Array.isArray(hits) ? hits : [];
  if (!arr.length) {
    const cov = opts.coverage || { total: 0, active: 0 };
    if (!cov.active) return `Abstention: aucun souvenir actif enregistre (${cov.total} entree(s) au total). Impossible de conclure.`;
    return `Abstention: aucun souvenir correspondant a "${opts.query || ''}" parmi ${cov.active} souvenir(s) actif(s). Ne pas inventer de fait.`;
  }
  const lines = arr.map((h) => {
    const from = new Date(h.validFrom || h.createdAt || 0).toISOString().slice(0, 10);
    const until = h.validTo ? ` -> ${new Date(h.validTo).toISOString().slice(0, 10)}` : '';
    const prov = `source=${h.source || 'inconnu'}, du ${from}${until}`;
    const sup = h.supersedes ? `, remplace #${h.supersedes}` : '';
    const tag = h.supersededBy ? `, REMPLACE par #${h.supersededBy}` : '';
    const kind = h.kind ? ` [${h.kind}]` : '';
    return `#${h.id}${kind} ${h.text} (${prov}${sup}${tag})`;
  });
  if (opts.includeHistory) return `Historique (y compris remplaces):\n${lines.join('\n')}`;
  return lines.join('\n');
}

// --- Registre de preuves (hypotheses, validite, contradictions) ---
const EVIDENCE_STATUS = new Set(['hypothese', 'validee', 'refutee', 'remplacee', 'incertaine']);

export function addEvidence(store, input = {}) {
  const claim = String(input.claim ?? input.text ?? '').trim();
  if (!claim) throw new Error('affirmation vide');
  const items = Array.isArray(store.read('evidence', [])) ? store.read('evidence', []) : [];
  const status = String(input.status || 'hypothese').toLowerCase();
  if (!EVIDENCE_STATUS.has(status)) throw new Error(`statut de preuve invalide (${[...EVIDENCE_STATUS].join('|')})`);
  const now = Date.now();
  const same = items.find((x) => x.claimKey === normKey(claim));
  if (same) {
    same.status = status;
    same.source = input.source !== undefined ? String(input.source) : same.source;
    same.contradicts = input.contradicts !== undefined ? String(input.contradicts) : same.contradicts;
    same.note = input.note !== undefined ? String(input.note) : same.note;
    same.updatedAt = now;
    if (input.validFrom !== undefined) same.validFrom = toTime(input.validFrom, now);
    store.write('evidence', items);
    return same;
  }
  const rec = {
    id: nextId('e', items),
    claimKey: normKey(claim),
    claim,
    status,
    source: String(input.source || ''),
    contradicts: input.contradicts ? String(input.contradicts) : null,
    note: input.note ? String(input.note) : '',
    validFrom: toTime(input.validFrom, now),
    createdAt: now,
    updatedAt: now,
  };
  items.push(rec);
  store.write('evidence', items);
  return rec;
}

export function searchEvidence(store, query) {
  const items = Array.isArray(store.read('evidence', [])) ? store.read('evidence', []) : [];
  const words = memoryTokens(query);
  if (!words.length) return items;
  return items.filter((x) => {
    const hay = normalize(`${x.claim} ${x.source || ''} ${x.note || ''} ${x.status}`);
    return words.some((w) => hay.includes(w));
  });
}
