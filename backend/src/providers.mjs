import fs from 'node:fs';

/**
 * Fournisseurs d'inference compatibles OpenAI (/v1/chat/completions).
 * - streaming SSE (llama.cpp/OpenAI) ou reponse en bloc (clone MobiInfer 8080) ;
 * - tool_calls natifs si supportsTools, sinon protocole texte TOOL_CALL ;
 * - enable_thinking=false uniquement pour les fournisseurs qui le demandent (Qwen3.5/OP15).
 */
export const DEFAULT_PROVIDERS = {
  qwen4: {
    label: 'Qwen4 35B (MobiInfer 8080)',
    baseUrl: 'http://127.0.0.1:8080/v1',
    model: 'qwen4-les-hexagon.gguf',
    apiKey: '',
    supportsTools: false,
    supportsVision: true,
    // L'API locale du moteur Qwen4 (fork MobiInfer) ne répond correctement qu'en streaming SSE.
    // Température 0 (greedy) déclenche un blocage du worker : garder 0.6 par défaut.
    stream: true,
    temperature: 0.6,
    thinkingKwarg: false,
    maxTokens: 768,
  },
  hexora: {
    label: 'Hexora Q40 (qwen4_serve 8081)',
    baseUrl: 'http://127.0.0.1:8081/v1',
    model: 'qwen4-les-hexagon',
    apiKey: '',
    supportsTools: false,
    supportsVision: false,
    stream: false,
    temperature: 0.6,
    thinkingKwarg: false,
    maxTokens: 128,
    // Contrat strict du moteur Hexora NPU/GPU (integration doc: 128 max, 64 Kio, pas de role tool, pas de redirection).
    strictQ40: true,
  },
  op15: {
    label: 'OP15 HTP (Qwen3.5 4B 8899)',
    baseUrl: 'http://127.0.0.1:8899/v1',
    model: 'local',
    apiKey: '',
    supportsTools: true,
    supportsVision: false,
    stream: true,
    thinkingKwarg: true,
    maxTokens: 768,
  },
  custom: {
    label: 'Personnalise (compatible OpenAI)',
    baseUrl: 'http://127.0.0.1:8000/v1',
    model: 'local',
    apiKey: '',
    supportsTools: true,
    supportsVision: false,
    stream: true,
    thinkingKwarg: false,
    maxTokens: 768,
  },
};

export function loadProviders(store) {
  const saved = store.read('providers', {});
  const out = {};
  for (const [key, def] of Object.entries(DEFAULT_PROVIDERS)) {
    out[key] = { ...def, ...(saved[key] || {}) };
  }
  // Cle API locale Qwen (par processus) partagee via fichier prive du backend.
  if (out.qwen4 && !out.qwen4.apiKey && process.env.HEXORA_QWEN_KEY_FILE) {
    try {
      const key = fs.readFileSync(process.env.HEXORA_QWEN_KEY_FILE, 'utf8').trim();
      if (key) out.qwen4.apiKey = key;
    } catch { /* fichier pas encore cree */ }
  }
  return out;
}

export function publicProvider(p) {
  const { apiKey, ...rest } = p;
  return { ...rest, hasApiKey: Boolean(apiKey) };
}

/** Brief d'outil (registre lean, principe ToolFunnel) : le detail complet est obtenu via tool_docs. */
function brief(text, max = 110) {
  const s = String(text || '').trim();
  const first = s.split(/(?<=\.)\s/)[0] || s;
  return first.length > max ? `${first.slice(0, max - 1)}…` : first;
}

function toOpenAiTools(tools) {
  return tools.map((t) => ({
    type: 'function',
    function: {
      name: t.id,
      description: brief(t.description, 140),
      parameters: {
        type: 'object',
        properties: Object.fromEntries(
          Object.entries(t.params || {}).map(([k, v]) => [k, { type: v.type || 'string', description: v.description || '' }]),
        ),
        required: Object.entries(t.params || {}).filter(([, v]) => v.required).map(([k]) => k),
      },
    },
  }));
}

function toolProtocolPrompt(tools) {
  return [
    'Tu es un agent Android. Tu peux appeler des outils pour agir sur l\'appareil ou la memoire.',
    'Outils disponibles (un par ligne, format: identifiant(parametres) : resume) :',
    ...tools.map((t) => {
      const params = Object.entries(t.params || {})
        .map(([k, v]) => `${k}${v.required ? '*' : ''}:${v.type || 'string'}`)
        .join(', ');
      return `- ${t.id}(${params})${t.confirm ? ' [confirmation]' : ''} : ${brief(t.description)}`;
    }),
    'Pour le detail complet d\'un outil (parametres, usage), appelle tool_docs avec {"tool_id":"..."} avant de l\'utiliser.',
    'Pour appeler un ou plusieurs outils, reponds UNIQUEMENT par une ou plusieurs lignes :',
    'TOOL_CALL identifiant {"param":"valeur"}',
    'Sans texte autour. Sinon reponds normalement en francais, de facon concise.',
  ].join('\n');
}

const TOOL_LINE = /^\s*TOOL_CALL\s+([A-Za-z0-9_]+)\s+(\{[^\n]*\})\s*$/;

export function parsePromptToolCalls(raw) {
  const lines = String(raw || '').split(/\r?\n/);
  const calls = [];
  const kept = [];
  for (const line of lines) {
    const m = line.match(TOOL_LINE);
    if (!m) {
      kept.push(line);
      continue;
    }
    let args = {};
    try {
      const parsed = JSON.parse(m[2]);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        args = Object.fromEntries(Object.entries(parsed).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]));
      }
    } catch {
      // ligne mal formee : ignoree comme appel, conservee en texte
      kept.push(line);
      continue;
    }
    calls.push({ id: `call_${calls.length}_${Date.now().toString(36)}`, toolId: m[1], args });
  }
  return { content: kept.join('\n').trim(), calls };
}

function endpointOf(provider) {
  return `${String(provider.baseUrl || '').replace(/\/+$/, '')}/chat/completions`;
}

function hasImageContent(messages) {
  return (Array.isArray(messages) ? messages : []).some((m) =>
    Array.isArray(m.content) && m.content.some((c) => c && c.type === 'image_url'));
}

/** Charge le projecteur vision Qwen4 a la demande via le pont natif (lazy mmproj). */
async function ensureQwenVisionIfNeeded(provider, messages) {
  if (!hasImageContent(messages)) return;
  if (!String(provider?.baseUrl || '').includes(':8080')) return;
  const base = String(process.env.NATIVE_BRIDGE_URL || '').replace(/\/+$/, '');
  if (!base) return;
  try {
    const headers = { 'Content-Type': 'application/json' };
    if (process.env.NATIVE_BRIDGE_TOKEN) headers['X-Hexora-Token'] = process.env.NATIVE_BRIDGE_TOKEN;
    const r = await fetch(`${base}/qwen/vision/ensure`, {
      method: 'POST', headers, body: '{}', signal: AbortSignal.timeout(45000),
    });
    const text = (await r.text()).trim();
    if (!r.ok) throw new Error(`HTTP ${r.status} ${text.slice(0, 160)}`);
    if (!/^vision (deja )?chargee/i.test(text)) throw new Error(text.slice(0, 240) || 'reponse vide');
  } catch (e) {
    throw new Error(`Chargement vision Qwen4 impossible : ${e.message}`);
  }
}

async function callFetch(fetchImpl, url, init) {
  try {
    return await fetchImpl(url, init);
  } catch (e) {
    if (e?.name === 'AbortError') throw e;
    const cause = e?.cause?.code || e?.cause?.message || e?.message || 'fetch failed';
    const hint = url.includes(':8080')
      ? ' — Qwen4 tourne sur le telephone : adb forward tcp:8080 tcp:8080 puis relance Local API dans MobiInfer Dev.'
      : url.includes(':8899')
        ? ' — OP15 HTP tourne sur le telephone : adb forward tcp:8899 tcp:8899 puis demarre llama-server.'
        : ' — verifie URL/port du fournisseur dans Reglages.';
    throw new Error(`Moteur injoignable (${url}) : ${cause}.${hint}`);
  }
}

function parseArgs(raw) {
  try {
    const obj = JSON.parse(raw || '{}');
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
      return Object.fromEntries(Object.entries(obj).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]));
    }
  } catch {
    // arguments non JSON : ignore
  }
  return {};
}

/**
 * Appelle le fournisseur. Retourne {content, toolCalls, usage, durationMs, tokensPerSecond}.
 * onDelta(delta) est appele pour chaque fragment de texte.
 */
export async function complete(provider, messages, tools, onDelta = () => {}, opts = {}) {
  const fetchImpl = opts.fetchImpl || globalThis.fetch;
  const started = Date.now();
  const promptMode = !provider.supportsTools && tools.length > 0;
  const outbound = promptMode
    ? [{ role: 'system', content: toolProtocolPrompt(tools) }, ...messages]
    : messages.slice();

  const strict = provider.strictQ40 === true;
  if (strict) {
    if (outbound.some((m) => m.role === 'tool')) {
      throw new Error('Contrat Hexora Q40 : le role tool n\'est pas transporte par ce moteur.');
    }
    if (!outbound.length || outbound.length > 128) {
      throw new Error('Contrat Hexora Q40 : 1 a 128 messages texte attendus.');
    }
  }
  const minted = strict ? Math.max(1, Math.min(128, Number(provider.maxTokens) || 128)) : (provider.maxTokens || 768);
  const temp = Number(provider.temperature ?? 0.6);
  const qwen4Provider = /:8080\b/.test(String(provider.baseUrl || '')) || /qwen4/i.test(String(provider.model || ''));
  if (!Number.isFinite(temp) || temp < 0 || temp > 2 || (qwen4Provider && temp <= 0)) {
    throw new Error(qwen4Provider
      ? 'Temperature invalide Qwen4 : valeur > 0 et <= 2 requise (0 refuse par le pont).'
      : 'Temperature invalide : valeur entre 0 et 2 requise.');
  }
  const body = {
    model: provider.model || 'local',
    messages: outbound,
    max_tokens: minted,
    temperature: temp,
  };
  if (strict && Buffer.byteLength(JSON.stringify(body), 'utf8') > 65536) {
    throw new Error('Contrat Hexora Q40 : charge > 65536 octets.');
  }
  if (provider.supportsTools && tools.length) {
    body.tools = toOpenAiTools(tools);
    body.tool_choice = 'auto';
  }
  if (provider.thinkingKwarg) body.chat_template_kwargs = { enable_thinking: false };
  if (provider.extraBody && typeof provider.extraBody === 'object') Object.assign(body, provider.extraBody);

  const headers = { 'Content-Type': 'application/json' };
  if (provider.apiKey) headers.Authorization = `Bearer ${provider.apiKey}`;

  await ensureQwenVisionIfNeeded(provider, outbound);

  let content = '';
  let nativeCalls = [];
  let usage = null;
  let timingTps = null;
  let finishReason = null;
  let decodeTps = null;
  let prefillTps = null;
  let ttftMs = null;
  const native = {};
  const streamStart = typeof performance !== 'undefined' ? performance.now() : Date.now();
  const pos = (n) => (Number.isFinite(Number(n)) && Number(n) > 0 ? Number(n) : null);

  if (provider.stream && !strict) {
    const res = await callFetch(fetchImpl, endpointOf(provider), {
      method: 'POST',
      headers,
      body: JSON.stringify({ ...body, stream: true, stream_options: { include_usage: true } }),
      signal: opts.signal,
    });
    if (!res.ok || !res.body) {
      const errText = await res.text().catch(() => '');
      throw new Error(`HTTP ${res.status} : ${errText.slice(0, 300)}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let sawDone = false;
    const callsByIndex = new Map();
    try {
      outer: for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || '';
        for (let li = 0; li < lines.length; li++) {
          const line = lines[li];
          const trimmed = line.trim();
          if (!trimmed.startsWith('data:')) continue;
          const payload = trimmed.slice(5).trim();
          if (!payload) continue;
          if (payload === '[DONE]') {
            for (let ri = li + 1; ri < lines.length; ri++) {
              if (lines[ri].trim()) throw new Error('Flux SSE : donnees apres [DONE]');
            }
            sawDone = true;
            break outer;
          }
          let chunk;
          try {
            chunk = JSON.parse(payload);
          } catch {
            throw new Error(`Flux SSE JSON invalide : ${payload.slice(0, 160)}`);
          }
          if (chunk.usage) usage = chunk.usage;
          const t = chunk.timings || {};
          Object.assign(native,t);
          const d = pos(t.predicted_per_second ?? chunk.tokens_per_second);
          if (d !== null) { decodeTps = d; timingTps = d; }
          const p = pos(t.prompt_per_second) ?? (pos(t.prompt_n) && pos(t.prompt_ms) ? 1000 * pos(t.prompt_n) / pos(t.prompt_ms) : null);
          if (p !== null) prefillTps = p;
          if (chunk.choices?.[0]?.finish_reason) finishReason = chunk.choices[0].finish_reason;
          const delta = chunk.choices?.[0]?.delta;
          if (!delta) continue;
          if (typeof delta.content === 'string' && delta.content) {
            if (ttftMs === null && delta.content.trim()) {
              const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
              ttftMs = Math.round(now - streamStart);
            }
            content += delta.content;
            onDelta(delta.content);
          }
          if (Array.isArray(delta.tool_calls)) {
            for (const tc of delta.tool_calls) {
              const idx = tc.index ?? 0;
              const acc = callsByIndex.get(idx) || { id: '', name: '', arguments: '' };
              if (tc.id) acc.id = tc.id;
              if (tc.function?.name) acc.name += tc.function.name;
              if (tc.function?.arguments) acc.arguments += tc.function.arguments;
              callsByIndex.set(idx, acc);
            }
          }
        }
      }
      if (!sawDone) throw new Error('Flux SSE incomplet : marqueur [DONE] absent');
      buffer += decoder.decode();
      if (buffer.trim()) throw new Error(`Flux SSE tronque : fragment sans fin de ligne (${buffer.slice(0, 80)})`);
    } finally {
      try { await reader.cancel(); } catch {}
    }
    nativeCalls = [...callsByIndex.entries()]
      .sort((a, b) => a[0] - b[0])
      .filter(([, c]) => c.name)
      .map(([idx, c]) => ({ id: c.id || `call_${idx}`, toolId: c.name, args: parseArgs(c.arguments) }));
  } else {
    const res = await callFetch(fetchImpl, endpointOf(provider), {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal: opts.signal,
      ...(strict ? { redirect: 'error' } : {}),
    });
    const raw = await res.text();
    if (!res.ok) throw new Error(`HTTP ${res.status} : ${raw.slice(0, 300)}`);
    let json;
    try {
      json = JSON.parse(raw);
    } catch {
      throw new Error(`Reponse non JSON : ${raw.slice(0, 200)}`);
    }
    const message = json.choices?.[0]?.message;
    if (!message) throw new Error(`Reponse sans choices/message : ${raw.slice(0, 200)}`);
    finishReason = json.choices?.[0]?.finish_reason || null;
    content = typeof message.content === 'string' ? message.content : '';
    usage = json.usage || null;
    Object.assign(native,json.timings || {});
    decodeTps=pos(native.predicted_per_second);
    prefillTps=pos(native.prompt_per_second);
    if (json.timings?.predicted_per_second) timingTps = Number(json.timings.predicted_per_second);
    if (Array.isArray(message.tool_calls)) {
      nativeCalls = message.tool_calls
        .filter((tc) => tc.function?.name)
        .map((tc, i) => ({ id: tc.id || `call_${i}`, toolId: tc.function.name, args: parseArgs(tc.function.arguments) }));
    }
  }

  let toolCalls = nativeCalls;
  const truncated = finishReason === 'length' || finishReason === 'max_tokens';
  // Une sortie tronquee ne doit jamais produire d'action (arguments potentiellement incomplets).
  if (promptMode && !toolCalls.length && !truncated) {
    const parsed = parsePromptToolCalls(content);
    if (parsed.calls.length) {
      toolCalls = parsed.calls;
      content = parsed.content;
    }
  }
  if (truncated) toolCalls = [];
  if (content && (!provider.stream || strict)) onDelta(content);

  const durationMs = Date.now() - started;
  let tokensPerSecond = timingTps;
  if (!tokensPerSecond && usage?.completion_tokens && durationMs > 0) {
    tokensPerSecond = usage.completion_tokens / (durationMs / 1000);
  }
  const count = v => Number.isSafeInteger(v) && v>=0 ? v : null;
  const generated = count(native.predicted_n) ?? count(usage?.completion_tokens);
  return { content, toolCalls, usage, durationMs, tokensPerSecond, finishReason, truncated,
    metrics: { decode_tps: decodeTps, prefill_tps: prefillTps, ttft_ms: ttftMs, generated,
      request_tps: generated!=null && durationMs>0 ? generated*1000/durationMs : null,
      draft:count(native.draft_n), accepted:count(native.draft_n_accepted), rollback:count(native.draft_rollback_rows) } };
}
