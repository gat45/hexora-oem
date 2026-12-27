import { randomUUID } from 'node:crypto';

const AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth';
const TOKEN_URL = 'https://oauth2.googleapis.com/token';
const API_BASE = 'https://gmail.googleapis.com/gmail/v1/users/me';
const SCOPE = 'https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/userinfo.email';

/** OAuth2 Gmail (code d'autorisation + refresh token), stocke dans data/gmail.json. */
export class GmailAuth {
  constructor(store) {
    this.store = store;
  }

  config() {
    return this.store.read('gmail', {});
  }

  save(patch) {
    const next = { ...this.config(), ...patch };
    this.store.write('gmail', next);
    return next;
  }

  status() {
    const c = this.config();
    return {
      configured: Boolean(c.clientId && c.clientSecret),
      connected: Boolean(c.refreshToken || c.accessToken),
      email: c.email || '',
      redirectUri: c.redirectUri || 'http://127.0.0.1:4317/api/gmail/callback',
      expiresAt: c.expiresAt || 0,
    };
  }

  authUrl() {
    const c = this.config();
    if (!c.clientId || !c.clientSecret) throw new Error('Client ID et Client Secret OAuth Google requis');
    const redirectUri = c.redirectUri || 'http://127.0.0.1:4317/api/gmail/callback';
    const state = randomUUID();
    this.save({ oauthState: state, redirectUri });
    const params = new URLSearchParams({
      client_id: c.clientId,
      redirect_uri: redirectUri,
      response_type: 'code',
      scope: SCOPE,
      access_type: 'offline',
      prompt: 'consent',
      state,
    });
    return `${AUTH_URL}?${params.toString()}`;
  }

  async exchange(code, state) {
    const c = this.config();
    if (!c.oauthState || state !== c.oauthState) throw new Error('Etat OAuth invalide ou expire');
    const redirectUri = c.redirectUri || 'http://127.0.0.1:4317/api/gmail/callback';
    const body = new URLSearchParams({
      code,
      client_id: c.clientId,
      client_secret: c.clientSecret,
      redirect_uri: redirectUri,
      grant_type: 'authorization_code',
    });
    const res = await fetch(TOKEN_URL, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body, signal: AbortSignal.timeout(12000) });
    const tok = await res.json();
    if (!res.ok || !tok.access_token) throw new Error(`Echange OAuth refuse : ${tok.error_description || tok.error || `HTTP ${res.status}`}`);
    let email = c.email || '';
    try {
      const ui = await fetch('https://www.googleapis.com/oauth2/v2/userinfo', { headers: { Authorization: `Bearer ${tok.access_token}` }, signal: AbortSignal.timeout(6000) });
      if (ui.ok) email = (await ui.json()).email || email;
    } catch { /* email optionnel */ }
    this.save({
      accessToken: tok.access_token,
      refreshToken: tok.refresh_token || c.refreshToken || '',
      expiresAt: Date.now() + (Number(tok.expires_in) || 3600) * 1000,
      email,
      oauthState: '',
    });
    return this.status();
  }

  async accessToken() {
    const c = this.config();
    if (c.accessToken && Date.now() < (c.expiresAt || 0) - 60000) return c.accessToken;
    if (!c.refreshToken) throw new Error('Gmail non connecte (aucun refresh token)');
    const body = new URLSearchParams({
      client_id: c.clientId,
      client_secret: c.clientSecret,
      refresh_token: c.refreshToken,
      grant_type: 'refresh_token',
    });
    const res = await fetch(TOKEN_URL, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body, signal: AbortSignal.timeout(12000) });
    const tok = await res.json();
    if (!res.ok || !tok.access_token) throw new Error(`Rafraichissement OAuth refuse : ${tok.error_description || tok.error || `HTTP ${res.status}`}`);
    this.save({ accessToken: tok.access_token, expiresAt: Date.now() + (Number(tok.expires_in) || 3600) * 1000 });
    return tok.access_token;
  }

  async api(pathname, { method = 'GET', body } = {}) {
    const token = await this.accessToken();
    const res = await fetch(`${API_BASE}${pathname}`, {
      method,
      headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(15000),
    });
    const text = await res.text();
    let json = null;
    try { json = JSON.parse(text); } catch { /* texte brut */ }
    if (!res.ok) throw new Error(`Gmail HTTP ${res.status} : ${json?.error?.message || text.slice(0, 200)}`);
    return json;
  }

  async search(query, maxResults = 5) {
    const n = Math.max(1, Math.min(10, Number(maxResults) || 5));
    const list = await this.api(`/messages?q=${encodeURIComponent(String(query || ''))}&maxResults=${n}`);
    const ids = (list.messages || []).slice(0, n);
    const out = [];
    for (const m of ids) {
      try {
        const msg = await this.api(`/messages/${encodeURIComponent(m.id)}?format=metadata&metadataHeaders=From&metadataHeaders=Subject&metadataHeaders=Date`);
        const hdr = Object.fromEntries((msg.payload?.headers || []).map((h) => [h.name.toLowerCase(), h.value]));
        out.push({ id: m.id, from: hdr.from || '', subject: hdr.subject || '(sans objet)', date: hdr.date || '', snippet: msg.snippet || '' });
      } catch (e) {
        out.push({ id: m.id, error: e.message });
      }
    }
    return out;
  }

  async send(to, subject, body) {
    const raw = [
      `To: ${String(to).trim()}`,
      `Subject: =?UTF-8?B?${Buffer.from(String(subject), 'utf8').toString('base64')}?=`,
      'MIME-Version: 1.0',
      'Content-Type: text/plain; charset=UTF-8',
      'Content-Transfer-Encoding: 8bit',
      '',
      String(body),
    ].join('\r\n');
    const encoded = Buffer.from(raw, 'utf8').toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    const res = await this.api('/messages/send', { method: 'POST', body: { raw: encoded } });
    return res.id || 'envoye';
  }

  disconnect() {
    const c = this.config();
    this.store.write('gmail', { clientId: c.clientId || '', clientSecret: c.clientSecret || '', redirectUri: c.redirectUri || '' });
    return this.status();
  }
}
