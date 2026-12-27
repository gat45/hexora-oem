import dns from 'node:dns/promises';
import net from 'node:net';

/** Garde-fou anti-SSRF (port de UrlSafety.kt) : http/https uniquement, hotes et IP privees bloques. */
function isBlockedIp(ip) {
  if (net.isIPv4(ip)) {
    const o = ip.split('.').map(Number);
    if (o[0] === 0 || o[0] === 10 || o[0] === 127) return true;
    if (o[0] === 100 && o[1] >= 64 && o[1] <= 127) return true; // CGNAT
    if (o[0] === 169 && o[1] === 254) return true; // link-local / metadata
    if (o[0] === 172 && o[1] >= 16 && o[1] <= 31) return true;
    if (o[0] === 192 && o[1] === 168) return true;
    if (o[0] === 192 && o[1] === 0 && (o[2] === 0 || o[2] === 2)) return true;
    if (o[0] === 198 && (o[1] === 18 || o[1] === 19)) return true;
    if (o[0] === 198 && o[1] === 51 && o[2] === 100) return true;
    if (o[0] === 203 && o[1] === 0 && o[2] === 113) return true;
    if (o[0] >= 224) return true; // multicast / reserve
    return false;
  }
  if (net.isIPv6(ip)) {
    const lower = ip.toLowerCase();
    if (lower === '::' || lower === '::1') return true;
    if (lower.startsWith('fe8') || lower.startsWith('fe9') || lower.startsWith('fea') || lower.startsWith('feb')) return true; // fe80::/10
    if (lower.startsWith('fc') || lower.startsWith('fd')) return true; // ULA
    if (lower.startsWith('ff')) return true; // multicast
    const mapped = lower.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
    if (mapped) return isBlockedIp(mapped[1]);
    return false;
  }
  return true;
}

const BLOCKED_HOSTS = new Set(['localhost', 'metadata.google.internal', 'metadata', 'instance-data']);

/** Verifie schema + hote + resolution DNS (toutes les adresses doivent etre publiques). */
export async function checkUrl(rawUrl) {
  let url;
  try {
    url = new URL(String(rawUrl));
  } catch {
    return { ok: false, reason: 'URL invalide' };
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return { ok: false, reason: 'schema non autorise (http/https seulement)' };
  if (url.username || url.password) return { ok: false, reason: 'identifiants dans l URL interdits' };
  const host = (url.hostname || '').toLowerCase().replace(/\.$/, '');
  if (!host) return { ok: false, reason: 'hote vide' };
  if (host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal') || BLOCKED_HOSTS.has(host)) {
    return { ok: false, reason: `hote local bloque : ${host}` };
  }
  if (net.isIP(host)) {
    return isBlockedIp(host) ? { ok: false, reason: `adresse privee bloquee : ${host}` } : { ok: true, url };
  }
  let addrs;
  try {
    addrs = await dns.lookup(host, { all: true, verbatim: true });
  } catch (e) {
    return { ok: false, reason: `resolution DNS impossible (${e.code || e.message})` };
  }
  if (!addrs.length) return { ok: false, reason: 'aucune adresse DNS' };
  const bad = addrs.find((a) => isBlockedIp(a.address));
  if (bad) return { ok: false, reason: `adresse privee bloquee : ${host} -> ${bad.address}` };
  return { ok: true, url };
}

const UA = 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Mobile Safari/537.36 HexoraHarness/1.0';

function decodeHtml(s) {
  return String(s)
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&#x([0-9a-f]+);/gi, (_m, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_m, d) => String.fromCodePoint(Number(d)));
}

export function htmlToText(html) {
  let s = String(html || '');
  s = s.replace(/<script[\s\S]*?<\/script>/gi, ' ').replace(/<style[\s\S]*?<\/style>/gi, ' ').replace(/<noscript[\s\S]*?<\/noscript>/gi, ' ');
  s = s.replace(/<\/(p|div|li|tr|h[1-6]|section|article|br)>/gi, '\n').replace(/<br\s*\/?>/gi, '\n');
  s = s.replace(/<[^>]+>/g, ' ');
  s = decodeHtml(s);
  return s.replace(/[ \t\f\v]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
}

function extractTitle(html) {
  const m = String(html || '').match(/<title[^>]*>([\s\S]*?)<\/title>/i);
  return m ? decodeHtml(m[1].replace(/\s+/g, ' ').trim()) : '';
}

async function fetchWithTimeout(url, opts, timeoutMs = 8000) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    return await fetch(url, { ...opts, signal: ac.signal });
  } finally {
    clearTimeout(timer);
  }
}

/** Telecharge une page avec re-verification SSRF a chaque redirection et lecture bornee. */
export async function fetchPage(rawUrl, { maxRedirects = 3, maxBytes = 500000, timeoutMs = 8000 } = {}) {
  let current = String(rawUrl);
  for (let hop = 0; hop <= maxRedirects; hop++) {
    const check = await checkUrl(current);
    if (!check.ok) throw new Error(check.reason);
    const res = await fetchWithTimeout(check.url, { headers: { 'User-Agent': UA, Accept: 'text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.5' }, redirect: 'manual' }, timeoutMs);
    if ([301, 302, 303, 307, 308].includes(res.status)) {
      const loc = res.headers.get('location');
      if (!loc) throw new Error(`redirection ${res.status} sans Location`);
      current = new URL(loc, check.url).toString();
      continue;
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const ctype = (res.headers.get('content-type') || '').toLowerCase();
    const allowed = ctype.includes('text/html') || ctype.includes('application/xhtml') || ctype.includes('text/plain') || ctype.includes('application/json');
    if (!allowed) throw new Error(`type de contenu non supporte : ${ctype || 'inconnu'}`);
    const reader = res.body.getReader();
    const chunks = [];
    let size = 0;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      chunks.push(value);
      size += value.length;
      if (size >= maxBytes) {
        await reader.cancel().catch(() => {});
        break;
      }
    }
    const buf = Buffer.concat(chunks.map((c) => Buffer.from(c)), Math.min(size, maxBytes));
    const raw = buf.toString('utf8');
    const isHtml = ctype.includes('html');
    const text = isHtml ? htmlToText(raw) : raw;
    return {
      url: check.url.toString(),
      title: isHtml ? (extractTitle(raw) || new URL(check.url).hostname) : new URL(check.url).hostname,
      text: text.slice(0, 20000),
      truncated: size >= maxBytes || text.length > 20000,
    };
  }
  throw new Error('trop de redirections');
}

/** Recherche DuckDuckGo HTML (sans cle API), resultats normalises. */
export async function searchWeb(query, maxResults = 5) {
  const q = String(query || '').trim();
  if (!q) throw new Error('requete vide');
  const url = `https://html.duckduckgo.com/html/?q=${encodeURIComponent(q)}`;
  const res = await fetchWithTimeout(url, { headers: { 'User-Agent': UA, Accept: 'text/html' } }, 10000);
  if (!res.ok) throw new Error(`DuckDuckGo HTTP ${res.status}`);
  const html = await res.text();
  const links = [...html.matchAll(/class="result__a"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/gi)];
  const snippets = [...html.matchAll(/class="result__snippet"[^>]*>([\s\S]*?)<\/a>/gi)].map((m) => htmlToText(m[1]));
  const out = [];
  const seen = new Set();
  for (let i = 0; i < links.length && out.length < maxResults; i++) {
    let href = decodeHtml(links[i][1]);
    if (href.startsWith('//')) href = `https:${href}`;
    try {
      const u = new URL(href);
      const uddg = u.searchParams.get('uddg');
      if (uddg) href = decodeURIComponent(uddg);
    } catch {
      continue;
    }
    if (!/^https?:\/\//i.test(href)) continue;
    const key = href.split('#')[0].replace(/\/$/, '');
    if (seen.has(key)) continue;
    seen.add(key);
    let domain = '';
    try { domain = new URL(href).hostname.replace(/^www\./, ''); } catch {}
    out.push({
      title: htmlToText(links[i][2]) || domain,
      url: key,
      domain,
      snippet: (snippets[i] || '').slice(0, 300),
    });
  }
  return out;
}

/** Recherche + lecture des pages pertinentes, contextes numerotes [SOURCE n]. */
export async function researchWeb(query, { maxResults = 5, maxPages = 3, maxCharsPerPage = 1500 } = {}) {
  const results = await searchWeb(query, maxResults);
  const seenDomains = new Set();
  const picked = [];
  for (const r of results) {
    if (picked.length >= maxPages) break;
    if (seenDomains.has(r.domain)) continue;
    seenDomains.add(r.domain);
    picked.push(r);
  }
  const sources = [];
  for (const r of picked) {
    try {
      const page = await fetchPage(r.url, { maxBytes: 300000, timeoutMs: 7000 });
      sources.push({
        n: sources.length + 1,
        title: page.title || r.title,
        url: page.url,
        domain: r.domain,
        excerpt: page.text.slice(0, maxCharsPerPage),
      });
    } catch (e) {
      sources.push({ n: sources.length + 1, title: r.title, url: r.url, domain: r.domain, excerpt: r.snippet || `(page non lue : ${e.message})`, failed: true });
    }
  }
  const context = sources.map((s) => `[SOURCE ${s.n}] ${s.title} — ${s.url}\n${s.excerpt}`).join('\n\n---\n\n');
  return { query, sources, context };
}
