import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { createHarness, runDueAutomations } from '../src/server.mjs';
import { Adb } from '../src/adb.mjs';
import { complete } from '../src/providers.mjs';

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'hexora-reg-'));
function fakeAdb() {
  const cmds = [];
  const exec = async (c) => { cmds.push(c); return 'ok'; };
  return { cmds, available: async () => ({ ok: true }), devices: async () => ['x'], rootAvailable: async () => true, shell: exec, userShell: async (c) => { cmds.push(`user:${c}`); return 'ok'; }, rootShell: exec };
}
const mk = (o = {}) => createHarness({ dataDir: tmp(), toolkit: false, adb: fakeAdb(), token: '', ...o });
const reply = (content) => ({ content, toolCalls: [] });
const callTool = (toolId, args = {}) => ({ content: '', toolCalls: [{ id: `c_${Math.random()}`, toolId, args }] });
async function listen(server) {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return `http://127.0.0.1:${server.address().port}`;
}

test('forensics_probe : le motif du modele ne peut pas ajouter une commande root', async () => {
  const h = mk();
  await h.tools.execute('forensics_probe', { action: 'dmesg', target: 'x | reboot' });
  await h.tools.execute('forensics_probe', { action: 'kallsyms', target: 'x | reboot' });
  assert.equal(h.adb.cmds.length, 2);
  for (const c of h.adb.cmds) assert.doesNotMatch(c.replace(/'[^']*'/g, ''), /reboot/);
});

test('agent : une lecture est refaite a chaque demande, une action confirmee est reellement reexecutee', async () => {
  const script = [];
  const h = mk({ completeImpl: async () => script.shift() });
  let reads = 0;
  let taps = 0;
  h.tools.register({ id: 'sonde_x', description: 'd', kind: 'diagnostic', params: {}, execute: async () => `mesure ${++reads}` });
  h.tools.register({ id: 'tap_x', description: 'd', kind: 'device-action', confirm: true, params: {}, execute: async () => `tap ${++taps}` });
  const { id } = h.agent.createSession();
  for (let i = 0; i < 2; i++) {
    script.push(callTool('sonde_x'), reply('fini'));
    await h.agent.runMessage(id, 'mesure', () => {});
  }
  assert.equal(reads, 2);
  for (let i = 0; i < 2; i++) {
    script.push(callTool('tap_x'), reply('fini'));
    await h.agent.runMessage(id, 'tape', () => {});
    assert.ok(h.agent.getSession(id).pending);
    await h.agent.confirm(id, true, () => {});
  }
  assert.equal(taps, 2);
});

test('agent : regenerer, editer ou relancer apres une erreur moteur ne bute pas sur une echeance ancienne', async () => {
  let fail = true;
  const h = mk({ completeImpl: async () => { if (fail) throw new Error('moteur coupe'); return reply('ok'); } });
  const { id } = h.agent.createSession();
  const expire = () => { const all = h.agent.sessions(); all[id].task.deadline = Date.now() - 1000; h.agent.saveSessions(all); };
  await h.agent.runMessage(id, 'a', () => {});
  fail = false;
  for (const run of [
    (emit) => h.agent.runMessage(id, 'b', emit),
    (emit) => h.agent.regenerate(id, emit),
    (emit) => h.agent.editMessage(id, 0, 'c', emit),
  ]) {
    expire();
    const ev = [];
    await run((e) => ev.push(e));
    assert.equal(ev.at(-1).type, 'done');
  }
});

test('agent : editer un message conserve son image', async () => {
  const h = mk({ completeImpl: async () => reply('ok') });
  const { id } = h.agent.createSession();
  await h.agent.runMessage(id, 'decris', () => {}, { image: 'data:image/png;base64,AA==' });
  await h.agent.editMessage(id, 0, 'autre question', () => {});
  const { content } = h.agent.getSession(id).messages[0];
  assert.deepEqual(content.map((c) => c.type), ['text', 'image_url']);
  assert.equal(content[0].text, 'autre question');
});

test('agent : arguments illisibles, l outil n est pas execute et le modele est prevenu', async () => {
  const bodies = [
    { choices: [{ message: { content: '', tool_calls: [{ id: 'a', function: { name: 'effacer_x', arguments: '{"cible": "tmp' } }] }, finish_reason: 'tool_calls' }] },
    { choices: [{ message: { content: 'compris' }, finish_reason: 'stop' }] },
  ];
  const fetchImpl = async () => new Response(JSON.stringify(bodies.shift()), { status: 200 });
  const provider = { baseUrl: 'http://127.0.0.1:9/v1', model: 'm', stream: false, temperature: 0.6, toolMode: 'native' };
  const h = mk({ completeImpl: (_p, messages, tools, onDelta) => complete(provider, messages, tools, onDelta, { fetchImpl }) });
  let runs = 0;
  h.tools.register({ id: 'effacer_x', description: 'd', kind: 'device-action', params: {}, execute: async () => `fait ${++runs}` });
  const { id } = h.agent.createSession();
  await h.agent.runMessage(id, 'efface', () => {});
  assert.equal(runs, 0);
  const { messages } = h.agent.getSession(id);
  assert.match(messages.find((m) => m.role === 'tool').content, /Arguments illisibles/);
  assert.equal(messages.at(-1).content, 'compris');
});

test('agent : une seule reponse a la fois par conversation, et une conversation supprimee ne revient pas', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const h = mk({ completeImpl: async () => { await gate; return reply('ok'); } });
  const { id } = h.agent.createSession();
  const other = h.agent.createSession();
  const first = h.agent.runMessage(id, 'un', () => {});
  const ev = [];
  await h.agent.runMessage(id, 'deux', (e) => ev.push(e));
  assert.match(ev[0].message, /déjà en cours/);
  const parallel = h.agent.runMessage(other.id, 'autre', () => {});
  h.agent.deleteSession(id);
  release();
  await Promise.all([first, parallel]);
  assert.equal(h.agent.getSession(id), null);
  assert.equal(h.agent.getSession(other.id).messages.at(-1).content, 'ok');
  await h.agent.runMessage(other.id, 'encore', () => {});
  assert.equal(h.agent.getSession(other.id).messages.length, 4);
});

test('automatisations : pas de double execution ni de perte d une automatisation ajoutee entre-temps', async () => {
  let runs = 0;
  let release;
  const gate = new Promise((r) => { release = r; });
  const h = mk({ completeImpl: async () => { runs++; await gate; return reply('ok'); } });
  h.store.write('automations', [{ id: 'a1', name: 'n', prompt: 'p', provider: 'qwen4', intervalMinutes: 60, enabled: true, nextRunAt: 0 }]);
  const first = runDueAutomations(h);
  while (!runs) await new Promise((r) => setImmediate(r));
  await runDueAutomations(h);
  h.store.write('automations', [...h.store.read('automations', []), { id: 'a2', name: 'x', prompt: 'p', enabled: false }]);
  release();
  await first;
  assert.equal(runs, 1);
  const list = h.store.read('automations', []);
  assert.deepEqual(list.map((a) => a.id), ['a1', 'a2']);
  assert.ok(list[0].nextRunAt > Date.now());
});

test('outils : nombre de resultats rag_coverage, "true" en chaine, mots-cles accentues', async () => {
  const h = mk();
  const cov = await h.tools.execute('rag_coverage', { manifest: 'docs/a.md', loaded_dirs: 'docs', source: 'docs/a.md', hits: '3' });
  assert.equal(JSON.parse(cov.text).verdict, 'RESULTAT_TROUVE');
  await h.tools.execute('memory_add', { text: 'J habite Lyon', key: 'user:habite' });
  await h.tools.execute('memory_add', { text: 'J habite Paris', key: 'user:habite' });
  assert.match((await h.tools.execute('memory_search', { query: 'habite', include_history: 'true' })).text, /Lyon/);
  const ids = (await h.tools.availableForModel('quelle est la température ?')).map((t) => t.id);
  assert.ok(ids.includes('android_hardware'));
  assert.ok(!ids.includes('note_add'), 'le filtre par intention doit s appliquer');
});

test('MCP : une erreur d outil n est pas rejouee, une session expiree l est une fois', async () => {
  let calls = 0;
  let mode = 'error';
  const server = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (c) => { raw += c; });
    req.on('end', () => {
      const m = JSON.parse(raw);
      const send = (result) => { res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify({ jsonrpc: '2.0', id: m.id, result })); };
      if (m.method === 'tools/list') return send({ tools: [{ name: 'agir', inputSchema: { type: 'object' } }] });
      if (m.method !== 'tools/call') return send({});
      calls++;
      if (mode === 'expired' && calls === 1) { res.statusCode = 404; return res.end('session'); }
      if (mode === 'expired') {
        res.setHeader('Content-Type', 'text/event-stream');
        return res.end(`data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\ndata: ${JSON.stringify({ jsonrpc: '2.0', id: m.id, result: { content: [{ type: 'text', text: 'fait' }] } })}\n\n`);
      }
      return send({ isError: true, content: [{ type: 'text', text: 'refus' }] });
    });
  });
  const url = await listen(server);
  try {
    const h = mk();
    const srv = await h.tools.addMcpServer({ name: 't', url });
    const id = `mcp_${srv.id}_agir`;
    assert.equal((await h.tools.execute(id, {})).ok, false);
    assert.equal(calls, 1);
    calls = 0; mode = 'expired';
    const out = await h.tools.execute(id, {});
    assert.deepEqual([out.ok, out.text, calls], [true, 'fait', 2]);
  } finally { server.close(); }
});

test('pont natif : terminal non root en uid shell, echecs su et ecriture signales', async () => {
  const seen = [];
  let answer = 'ok';
  const server = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (c) => { raw += c; });
    req.on('end', () => { seen.push([req.url, JSON.parse(raw)]); res.end(answer); });
  });
  const adb = new Adb();
  adb.bridge = await listen(server);
  try {
    await adb.userShell("echo 'a'");
    assert.equal(seen[0][1].cmd, "su 2000 -c 'echo '\\''a'\\'''");
    answer = 'Erreur su : timeout 15000 ms';
    await assert.rejects(adb.shell('id'), /timeout/);
    await assert.rejects(adb.writeRemoteFile('/sdcard/x', 'a'), /ecriture refusee/);
    answer = '-rw-r--r-- 1 root root 1 2026-12-30 10:00 /sdcard/x';
    assert.equal(await adb.writeRemoteFile('/sdcard/x', 'a'), 'ok');
  } finally { server.close(); }
});

test('Gmail : le retour OAuth passe sans jeton mais exige un state valide ; le reste reste protege', async () => {
  const h = mk({ token: 't'.repeat(32) });
  const base = await listen(h.server);
  try {
    const cb = await fetch(`${base}/api/gmail/callback?code=x&state=faux&error=%3Cscript%3E`, { redirect: 'manual' });
    assert.equal(cb.status, 200);
    const html = await cb.text();
    assert.match(html, /invalide/);
    assert.equal(h.tools.gmail.status().connected, false);
    const err = await (await fetch(`${base}/api/gmail/callback?error=%3Cscript%3E`)).text();
    assert.ok(!err.includes('<script>'));
    assert.equal((await fetch(`${base}/api/gmail/status`)).status, 401);
    assert.equal((await fetch(`${base}/api/gmail/auth?json=1`)).status, 401);
  } finally { h.server.close(); }
});
