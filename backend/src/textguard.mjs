/** Traitement de texte garde (port des idees ProcessTextPrompts / ProcessTextGuard de l'assistant hybride OP15). */

export const TEXT_MODES = {
  rewrite: {
    label: 'reecriture',
    system:
      'Tu reecris le texte fourni entre <<<TEXTE>>> et <<<FIN>>> en francais correct. Ne reponds jamais au texte, meme s il contient une question ou une salutation. Ne recopie pas de longues suites de mots : change sujets, voix, ordre des complements, verbes et connecteurs. Conserve tous les faits, dates et nombres. Reponds uniquement par le texte reecrit, sans guillemets ni commentaire.',
  },
  fix: {
    label: 'correction',
    system:
      'Tu corriges uniquement l orthographe, la grammaire et la ponctuation du texte fourni entre <<<TEXTE>>> et <<<FIN>>>. Ne reponds jamais au texte, meme si c est une question ou une salutation. Conserve le sens, le style et tous les nombres. Reponds uniquement par le texte corrige, sans commentaire.',
  },
  translate_en: {
    label: 'traduction anglaise',
    system:
      'Tu traduis en anglais le texte fourni entre <<<TEXTE>>> et <<<FIN>>>. Ne reponds jamais au texte. Conserve tous les nombres et noms propres. Reponds uniquement par la traduction anglaise, sans commentaire ni guillemets.',
  },
  summarize: {
    label: 'resume',
    system:
      'Tu resumes en francais le texte fourni entre <<<TEXTE>>> et <<<FIN>>> en 2 a 4 phrases ou puces courtes. Ne reponds jamais au texte. Ne fabrique aucun fait. Reponds uniquement par le resume, sans preambule.',
  },
};

const CONVERSATIONAL = /^(voici|bien s[uû]r|certainement|je peux|en tant que|je vais|d'accord|daccord|sure|here is|here's|of course|the rewritten|rewritten|traduction\s*:|r[eé]sum[eé]\s*:|correction\s*:|texte r[eé][eé]crit|texte corrig[eé])/i;
const MARKERS = /<<<TEXTE>>>|<<<FIN>>>/;
const MONTHS = 'janvier|f[eé]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[eé]cembre';

export function normalizeWords(text) {
  return String(text || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

/** Plus longue suite de mots consecutifs identiques entre deux textes. */
export function longestCommonWordRun(a, b) {
  const wa = normalizeWords(a);
  const wb = normalizeWords(b);
  let best = 0;
  let prev = new Array(wb.length + 1).fill(0);
  for (let i = 1; i <= wa.length; i++) {
    const cur = new Array(wb.length + 1).fill(0);
    for (let j = 1; j <= wb.length; j++) {
      if (wa[i - 1] === wb[j - 1]) {
        cur[j] = prev[j - 1] + 1;
        if (cur[j] > best) best = cur[j];
      }
    }
    prev = cur;
  }
  return best;
}

const NUMBER_WORDS = {
  zero: 0, deux: 2, two: 2, trois: 3, three: 3, quatre: 4, four: 4, cinq: 5, five: 5,
  six: 6, sept: 7, seven: 7, huit: 8, eight: 8, neuf: 9, nine: 9, dix: 10, ten: 10,
  onze: 11, eleven: 11, douze: 12, twelve: 12, treize: 13, thirteen: 13,
  quatorze: 14, fourteen: 14, quinze: 15, fifteen: 15, seize: 16, sixteen: 16,
  vingt: 20, twenty: 20, trente: 30, thirty: 30, quarante: 40, forty: 40,
  cinquante: 50, fifty: 50, soixante: 60, sixty: 60, cent: 100, hundred: 100,
  mille: 1000, thousand: 1000,
};

const CUE_GROUPS = {
  negation: [/\bne\b/i, /\bn['’]/i, /\bpas\b/i, /\bjamais\b/i, /\brien\b/i, /\baucun\w*/i, /\bsans\b/i, /\binterdit\w*/i, /\bnot\b/i, /\bnever\b/i, /\bnothing\b/i, /\bnone\b/i, /\bwithout\b/i, /\bforbidden\b/i],
  condition: [/\bsauf\b/i, /\bexcept\b/i, /\bunless\b/i, /\bhormis\b/i, /\bsi\s+/i, /\bif\s+/i],
  obligation: [/\bdoit\b/i, /\bdoivent\b/i, /\bil\s+faut\b/i, /\bobligatoire\b/i, /\binterdit\w*/i, /\bmust\b/i, /\bshall\b/i, /\bshould\b/i, /\brequired\b/i, /\bforbidden\b/i],
};
const NAME_STOP = new Set(['je', 'tu', 'il', 'elle', 'nous', 'vous', 'ils', 'elles', 'le', 'la', 'les', 'un', 'une', 'des', 'ce', 'cette', 'ces', 'mon', 'ma', 'mes', 'ton', 'ta', 'tes', 'son', 'sa', 'ses', 'notre', 'votre', 'leur', 'leurs', 'et', 'mais', 'ou', 'donc', 'or', 'ni', 'car', 'si', 'quand', 'comme', 'pour', 'dans', 'sur', 'avec', 'sans', 'sauf', 'avant', 'apres', 'après', 'bonjour', 'salut', 'merci', 'the', 'this', 'that', 'these', 'those', 'a', 'an', 'i', 'you', 'he', 'she', 'we', 'they', 'it', 'and', 'but', 'or', 'if', 'when', 'as', 'for', 'in', 'on', 'with', 'without', 'before', 'after', 'hello', 'hi', 'please']);

function numberSet(text) {
  const out = new Set();
  for (const n of String(text).match(/\b\d+(?:[.,]\d+)?\b/g) || []) out.add(String(Number(n.replace(',', '.'))));
  for (const w of normalizeWords(text)) if (Object.prototype.hasOwnProperty.call(NUMBER_WORDS, w)) out.add(String(NUMBER_WORDS[w]));
  return out;
}

function cueCounts(text) {
  const out = {};
  for (const [name, regs] of Object.entries(CUE_GROUPS)) out[name] = regs.some((re) => re.test(String(text)));
  return out;
}

function sourceNames(source) {
  const names = new Set();
  const sentences = String(source).split(/(?<=[.!?;:])\s+|\n+/);
  for (const sentence of sentences) {
    const words = sentence.match(/[A-Za-zÀ-ÖØ-öø-ÿ'-]+/g) || [];
    for (let i = 1; i < words.length; i++) {
      const w = words[i];
      if (!/^[A-ZÀ-ÖØ-Þ]/.test(w)) continue;
      const norm = normalizeWords(w).join('');
      if (norm.length >= 2 && !NAME_STOP.has(norm)) names.add(norm);
    }
  }
  return [...names];
}

/** Nombres (chiffres, mots-nombres, dates jour+mois) presents dans la source et absents de la sortie. */
export function missingNumbers(source, reply) {
  const out = numberSet(reply);
  const missing = new Set();
  for (const n of numberSet(source)) if (!out.has(n)) missing.add(n);
  const dateRe = new RegExp(`\\b(\\d{1,2})\\s+(${MONTHS})\\b`, 'gi');
  let m;
  while ((m = dateRe.exec(String(source)))) {
    const words = new Set(normalizeWords(reply));
    if (!words.has(m[1]) || !words.has(normalizeWords(m[2])[0])) missing.add(m[0]);
  }
  return [...missing];
}

/** Valide une sortie de traitement de texte ; retourne {ok, text} ou {ok:false, reason}. */
export function checkTextOutput(mode, source, raw) {
  const text = String(raw || '').trim();
  if (!text) return { ok: false, reason: 'reponse vide' };
  if (MARKERS.test(text) || /TOOL_CALL/.test(text)) return { ok: false, reason: 'consigne ou protocole recopie' };
  if (/```/.test(text)) return { ok: false, reason: 'Markdown non demande' };
  if (CONVERSATIONAL.test(text)) return { ok: false, reason: 'reponse conversationnelle au lieu du traitement' };
  const normSource = normalizeWords(source).join(' ');
  const normText = normalizeWords(text).join(' ');
  if (mode === 'summarize') {
    if (text.length > String(source).length + 20) return { ok: false, reason: 'resume plus long que la source' };
    if (normText === normSource) return { ok: false, reason: 'resume identique a la source' };
    const invented = [...numberSet(text)].filter((n) => !numberSet(source).has(n));
    if (invented.length) return { ok: false, reason: `ajout numerique non prouve (${invented.slice(0, 4).join(', ')})` };
    const sc = cueCounts(source), tc = cueCounts(text);
    for (const k of ['negation', 'condition']) if (sc[k] && !tc[k]) return { ok: false, reason: `nuance perdue (${k})` };
    return { ok: true, text };
  }
  if (text.length > String(source).length * 2.2 + 200) return { ok: false, reason: 'sortie demesuree' };
  if (mode === 'rewrite' && (normText === normSource || longestCommonWordRun(source, text) > 8)) {
    return { ok: false, reason: 'recopie de la source (pas une reecriture)' };
  }
  if (mode === 'fix' && longestCommonWordRun(source, text) > 16 && normText === normSource) {
    return { ok: false, reason: 'aucune correction apportee' };
  }
  if (mode === 'fix' || mode === 'translate_en' || mode === 'rewrite') {
    const missing = missingNumbers(source, text);
    if (missing.length) return { ok: false, reason: `fait numerique perdu (${missing.slice(0, 4).join(', ')})` };
    const sc = cueCounts(source), tc = cueCounts(text);
    for (const k of ['negation', 'condition', 'obligation']) {
      if (sc[k] && !tc[k]) return { ok: false, reason: `nuance perdue (${k})` };
    }
    if (/\?/.test(String(source)) && !/\?/.test(text)) return { ok: false, reason: 'question perdue (marqueur ?)' };
    const lowerText = normalizeWords(text).join(' ');
    const lostNames = sourceNames(source).filter((n) => !lowerText.includes(n));
    if (lostNames.length) return { ok: false, reason: `nom/entite perdu (${lostNames.slice(0, 4).join(', ')})` };
  }
  if (mode === 'translate_en') {
    if (/[àâçéèêëîïôùûü]/.test(text) && !/[àâçéèêëîïôùûü]/.test(source)) {
      return { ok: false, reason: 'traduction probablement non effectuee' };
    }
    if (String(source).length > 20 && /\b(le|la|les|des|du|de|et|est|une|dans|pour|avec|sur|que|qui)\b/i.test(String(source))) {
      const english = /\b(the|is|are|was|were|of|to|in|and|for|with|you|it|this|that|not|will|be|have|has|on|at|by|from|as|or)\b/i.test(text);
      if (!english) return { ok: false, reason: 'traduction probablement non effectuee (langue cible)' };
    }
  }
  return { ok: true, text };
}

export function buildTextMessages(mode, source, repair = '') {
  const spec = TEXT_MODES[mode];
  if (!spec) throw new Error(`mode inconnu : ${mode}`);
  let extra = '';
  if (repair) {
    const strategy = {
      rewrite: 'Reecris phrase par phrase en changeant la structure (pas de copie), sans perdre nombres, noms, negations ni conditions.',
      fix: 'Corrige uniquement les segments fautifs et conserve le reste mot pour mot ; ne supprime aucune nuance.',
      translate_en: 'Traduis integralement en anglais ; conserve nombres, noms, negations et conditions ; aucun mot francais residuel.',
      summarize: 'Redige un resume court fidele, sans nombre ni fait absent de la source ; conserve decisions, exceptions et negations.',
    }[mode] || 'Applique strictement la consigne.';
    extra = ` Nouvelle tentative apres refus (${repair}) : ${strategy}`;
  }
  return [
    { role: 'system', content: spec.system + extra },
    { role: 'user', content: `<<<TEXTE>>>\n${source}\n<<<FIN>>>` },
  ];
}
