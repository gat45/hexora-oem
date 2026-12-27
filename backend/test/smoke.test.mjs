import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { JsonStore } from '../src/store.mjs';
import { ToolRegistry } from '../src/tools.mjs';
import { Agent } from '../src/agent.mjs';
import { complete, parsePromptToolCalls } from '../src/providers.mjs';
import { checkTextOutput, buildTextMessages, longestCommonWordRun } from '../src/textguard.mjs';
import { checkUrl } from '../src/web.mjs';
import { parseOp15 } from '../src/op15.mjs';
import { createHarness } from '../src/server.mjs';

function tempDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'hexora-harness-'));
}

const noAdb = { devices: async () => [], available: async () => ({ ok: false, reason: 'test sans adb' }) };

test('registre : memoire locale, journal et activation', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const res = await tools.execute('memory_add', { text: 'je prefere le cafe' });
  assert.equal(res.ok, true);
  const hits = await tools.execute('memory_search', { query: 'cafe' });
  assert.match(hits.text, /cafe/);
  assert.equal(tools.journal().length, 2);
  assert.equal(tools.journal()[0].toolId, 'memory_search');
  assert.equal(tools.setEnabled('memory_add', false), true);
  const blocked = await tools.execute('memory_add', { text: 'x' });
  assert.equal(blocked.ok, false);
  assert.match(blocked.text, /desactive/);
  const rows = await tools.list();
  assert.equal(rows.find((r) => r.id === 'memory_add').enabled, false);
  // outil adb indisponible sans appareil
  const ui = await tools.execute('android_ui', {});
  assert.equal(ui.ok, false);
  assert.match(ui.text, /indisponible/);
});

test('agent : boucle outil -> resultat -> reponse finale', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const seen = [];
  let step = 0;
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    seen.push(messages);
    step++;
    if (step === 1) {
      return { content: '', toolCalls: [{ id: 'c1', toolId: 'memory_add', args: { text: 'aime le the' } }], usage: null };
    }
    onDelta('Note prise.');
    return { content: 'Note prise.', toolCalls: [], tokensPerSecond: 12.5 };
  };
  const agent = new Agent({ store, tools, completeImpl: fakeComplete });
  const events = [];
  const sid = await agent.runMessage('', 'Retiens que j aime le the', (e) => events.push(e));
  assert.ok(sid);
  const types = events.map((e) => e.type);
  assert.ok(types.includes('session'));
  assert.ok(types.includes('tool_start'));
  assert.ok(types.includes('tool_end'));
  assert.equal(types.at(-1), 'done');
  assert.equal(events.find((e) => e.type === 'done').tokensPerSecond, 12.5);
  const second = seen[1];
  assert.ok(second.some((m) => m.role === 'tool' && m.tool_call_id === 'c1' && m.content.includes('aime le the')));
  const session = agent.getSession(sid);
  assert.equal(session.messages.at(-1).content, 'Note prise.');
});

test('agent : action sensible suspendue, confirmer puis reprendre', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let executed = 0;
  tools.register({
    id: 'danger',
    description: 'action sensible de test',
    kind: 'test',
    confirm: true,
    params: { value: { type: 'string', required: true } },
    execute: async ({ value }) => {
      executed++;
      return `fait:${value}`;
    },
  });
  let step = 0;
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    step++;
    if (step === 1) return { content: '', toolCalls: [{ id: 'd1', toolId: 'danger', args: { value: 'oui' } }] };
    onDelta('Termine.');
    return { content: 'Termine.', toolCalls: [] };
  };
  const agent = new Agent({ store, tools, completeImpl: fakeComplete });
  const events = [];
  const sid = await agent.runMessage('', 'fais une action sensible', (e) => events.push(e));
  assert.equal(executed, 0);
  const conf = events.find((e) => e.type === 'confirmation');
  assert.ok(conf);
  assert.match(conf.description, /danger/);
  assert.equal(agent.getSession(sid).pending.call.id, 'd1');
  assert.equal(events.some((e) => e.type === 'done'), false);

  const after = [];
  await agent.confirm(sid, true, (e) => after.push(e));
  assert.equal(executed, 1);
  assert.ok(after.some((e) => e.type === 'tool_end' && e.ok === true && e.text === 'fait:oui'));
  assert.equal(after.at(-1).type, 'done');
  assert.equal(agent.getSession(sid).pending, null);
  assert.equal(agent.getSession(sid).messages.at(-1).content, 'Termine.');
});

test('agent : annulation d une action sensible', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let executed = 0;
  tools.register({
    id: 'danger2',
    description: 'action sensible',
    kind: 'test',
    confirm: true,
    params: {},
    execute: async () => {
      executed++;
      return 'jamais';
    },
  });
  let step = 0;
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    step++;
    if (step === 1) return { content: '', toolCalls: [{ id: 'x1', toolId: 'danger2', args: {} }] };
    return { content: 'Ok annule.', toolCalls: [] };
  };
  const agent = new Agent({ store, tools, completeImpl: fakeComplete });
  const sid = await agent.runMessage('', 'action', () => {});
  const after = [];
  await agent.confirm(sid, false, (e) => after.push(e));
  assert.equal(executed, 0);
  assert.ok(after.some((e) => e.type === 'tool_end' && e.cancelled === true));
  assert.equal(after.at(-1).type, 'done');
  assert.ok(agent.getSession(sid).messages.some((m) => m.role === 'tool' && m.content.includes('annulee')));
});

test('protocole texte TOOL_CALL : parsing et fournisseur sans tool-calling', async () => {
  const parsed = parsePromptToolCalls('TOOL_CALL memory_add {"text":"bonjour"}\nTOOL_CALL memory_search {"query":"bonjour"}');
  assert.equal(parsed.calls.length, 2);
  assert.equal(parsed.calls[0].toolId, 'memory_add');
  assert.equal(parsed.content, '');

  let sentBody = null;
  const fakeFetch = async (url, init) => {
    sentBody = JSON.parse(init.body);
    return {
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          choices: [{ message: { role: 'assistant', content: 'TOOL_CALL memory_add {"text":"sel"}', tool_calls: [] } }],
          usage: { completion_tokens: 5, prompt_tokens: 10 },
          timings: { predicted_per_second: 9.3 },
        }),
    };
  };
  const provider = {
    baseUrl: 'http://127.0.0.1:8080/v1',
    model: 'qwen4-les-hexagon.gguf',
    supportsTools: false,
    stream: false,
  };
  const tools = [{ id: 'memory_add', description: 'ajoute', params: { text: { type: 'string', required: true } } }];
  const out = await complete(provider, [{ role: 'user', content: 'retiens sel' }], tools, () => {}, { fetchImpl: fakeFetch });
  assert.equal(out.toolCalls.length, 1);
  assert.equal(out.toolCalls[0].toolId, 'memory_add');
  assert.equal(out.toolCalls[0].args.text, 'sel');
  assert.equal(out.tokensPerSecond, 9.3);
  assert.equal(sentBody.chat_template_kwargs, undefined, 'pas de chat_template_kwargs pour Qwen4');
  assert.equal(sentBody.tools, undefined, 'pas de tools natifs');
  assert.match(sentBody.messages[0].content, /TOOL_CALL/);
});

test('agent : regenerer, editer et compacter le contexte', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    const lastUser = [...messages].reverse().find((m) => m.role === 'user')?.content || '';
    const text = `Reponse a ${lastUser}`;
    onDelta(text);
    return { content: text, toolCalls: [] };
  };
  const agent = new Agent({ store, tools, completeImpl: fakeComplete });
  let sid = await agent.runMessage('', 'un', () => {});
  assert.equal(agent.getSession(sid).messages.at(-1).content, 'Reponse a un');
  await agent.regenerate(sid, () => {});
  const afterRegen = agent.getSession(sid).messages;
  assert.equal(afterRegen.filter((m) => m.role === 'assistant').length, 1);
  assert.equal(afterRegen.at(-1).content, 'Reponse a un');
  await agent.editMessage(sid, 0, 'deux', () => {});
  const afterEdit = agent.getSession(sid).messages;
  assert.equal(afterEdit[0].content, 'deux');
  assert.equal(afterEdit.at(-1).content, 'Reponse a deux');

  // compaction : un long historique reste sous le budget (~24k) et garde le dernier message
  const s = agent.getSession(sid);
  s.messages = [];
  for (let i = 0; i < 60; i++) {
    s.messages.push({ role: 'user', content: `question ${i} ` + 'x'.repeat(900) });
    s.messages.push({ role: 'assistant', content: `reponse ${i} ` + 'y'.repeat(900) });
  }
  agent.save(s);
  const built = agent.buildMessages(agent.getSession(sid));
  const total = built.reduce((n, m) => n + String(m.content || '').length, 0);
  assert.ok(total <= 26000, `contexte compacte trop grand : ${total}`);
  assert.match(built.at(-1).content, /reponse 59/);
});

test('outils : app_card, epinglage et filtrage par intention', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const builtin = await tools.execute('app_card', { package: 'com.android.settings' });
  assert.equal(builtin.ok, true);
  assert.match(builtin.text, /Parametres Android/);
  const set = await tools.execute('app_card', { package: 'com.test.app', action: 'set', note: 'aller dans l\'onglet B' });
  assert.equal(set.ok, true);
  const got = await tools.execute('app_card', { package: 'com.test.app' });
  assert.match(got.text, /onglet B/);

  assert.equal(await tools.setPinned('memory_search', true), true);
  const rows = await tools.list();
  assert.equal(rows.find((r) => r.id === 'memory_search').pinned, true);
  const selected = await tools.availableForModel('liste les outils disponibles');
  assert.ok(selected.some((t) => t.id === 'memory_search'), 'outil epingle toujours propose');
  assert.ok(selected.some((t) => t.id === 'list_tools'), 'outil correspondant a l intention propose');
  assert.ok(!selected.some((t) => t.id === 'memory_add'), 'outil hors intention filtre');
  const all = await tools.availableForModel('bonjour');
  assert.ok(all.some((t) => t.id === 'memory_add'), 'sans mot-cle reconnu, tout est propose');
});

test('MCP : facade JSON-RPC (initialize, tools/list, tools/call)', async () => {
  const dir = tempDir();
  const harness = createHarness({ dataDir: dir, frontendDir: path.join(dir, 'no-front'), adb: noAdb, toolkit: false, bridge: false, completeImpl: async () => ({ content: 'x', toolCalls: [] }) });
  await new Promise((resolve) => harness.server.listen(0, '127.0.0.1', resolve));
  const { port } = harness.server.address();
  const base = `http://127.0.0.1:${port}`;
  const rpc = async (method, params) => (await fetch(`${base}/mcp`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }) })).json();
  try {
    const init = await rpc('initialize', { protocolVersion: '2025-06-18' });
    assert.equal(init.result.serverInfo.name, 'hexora-harness');
    const list = await rpc('tools/list', {});
    const names = list.result.tools.map((t) => t.name);
    assert.ok(names.includes('memory_add'));
    assert.ok(names.includes('app_card'));
    assert.ok(names.includes('tool_docs'));
    const call = await rpc('tools/call', { name: 'memory_add', arguments: { text: 'via mcp' } });
    assert.equal(call.result.isError, false);
    assert.match(call.result.content[0].text, /via mcp/);
    const denied = await rpc('tools/call', { name: 'android_tap', arguments: { x: 1, y: 1 } });
    assert.equal(denied.result.isError, true);
  } finally {
    await new Promise((resolve) => harness.server.close(resolve));
  }
});

test('OP15 : parsing du tableau de bord materiel', () => {
  const raw = [
    '@@ID', 'uid=0(root) gid=0(root)',
    '@@DEV', 'CPH2747', 'OP5E0A', '16', 'V16.1.0', 'SM8850', 'sun', 'Adreno840v2',
    '@@ROOT', '31.1:MAGISK:R', 'Enforcing', '6.6.0',
    '@@MEM', 'MemTotal:       15475012 kB', 'MemAvailable:    3000000 kB', 'SwapTotal:       2000000 kB', 'SwapFree:        1000000 kB',
    '@@LOAD', '6.50 7.30 7.70 1/100 123', '756928.46 100.0',
    '@@STAT', 'cpu  100 0 100 800 0 0 0 0', 'cpu  150 0 150 1200 0 0 0 0',
    '@@CPU', 'core=cpu0 online=1 freq=2000000 min=300000 max=3600000 policy=policy0',
    '@@GPU', '191000000', '1200000000', '10 90', '25 %', '40300', 'Adreno840v2',
    '@@NPU', '[ro.boot.vendor.qspa.npu]: [enabled]', '[init.svc.vendor.cdsprpcd]: [running]',
    '@@DEVFREQ', '3d00000.qcom,kgsl-3d0 cur=191000000 max=1200000000 load=5',
    '@@THERMAL', 'cpu-0=45000=none', 'cpu-hw-trip-0=95000=none', 'soc=52000=none',
    '@@BAT', '  level: 80', '  temperature: 335', '  voltage: 4200', '  status: 2',
    '@@STO', 'Filesystem       1K-blocks      Used Available Use% Mounted on', '/dev/block/dm-91 479108156 465892724 13215432 98% /data', '/dev/block/dm-39 438728 438000 0 100% /vendor',
    '@@PROCS', '  PID    RSS NAME', ' 1234 1500000 com.big.app', ' 5678 900000 com.other.app:remote', '    1 7000 init',
  ].join('\n');
  const d = parseOp15(raw, true);
  assert.equal(d.device.model, 'CPH2747');
  assert.equal(d.root.available, true);
  assert.equal(d.root.magisk, '31.1:MAGISK:R');
  assert.equal(d.memory.usedPercent, 80.6);
  assert.equal(d.cpu.usagePercent, 20);
  assert.equal(d.cpu.cores[0].freqMhz, 2000);
  assert.equal(d.gpu.model, 'Adreno840v2');
  assert.equal(d.gpu.freqMhz, 191);
  assert.equal(d.gpu.maxMhz, 1200);
  assert.equal(d.gpu.busyPercent, 25);
  assert.equal(d.gpu.tempC, 40.3);
  assert.match(d.npu.summary, /Hexagon HTP v81/);
  assert.match(d.npu.summary, /CDSP actifs/);
  assert.equal(d.thermal.length, 2, 'les zones trip sont exclues');
  assert.equal(d.maxTempC, 52);
  assert.equal(d.battery.level, 80);
  assert.equal(d.battery.tempC, 33.5);
  assert.equal(d.storage.length, 2);
  assert.equal(d.storage[0].mount, '/data');
  assert.equal(d.storage[0].usedPercent, 98);
  assert.equal(d.storage[0].label, 'Données utilisateur');
  assert.equal(d.storage[1].mount, '/vendor');
  assert.equal(d.processes[0].name, 'com.big.app');
  assert.equal(d.processes[0].pid, 1234);
  assert.equal(d.processes[0].rssMb, 1464.8);
  assert.equal(d.processes.length, 2, 'init (pid 1) exclu');
});

test('outils : root, OEM, AICore et AI Unit geres par le registre', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const rows = await tools.list();
  const ids = new Set(rows.map((r) => r.id));
  for (const id of ['root_status', 'root_hardware', 'root_files', 'root_write', 'root_delete', 'root_exec',
    'oem_status', 'oem_translate', 'oem_ocr_scan', 'oem_oconnect',
    'aicore_status', 'aicore_summarize', 'aicore_proofread', 'aicore_rewrite',
    'aiunit_status', 'aiunit_translate', 'aiunit_call']) {
    assert.ok(ids.has(id), `outil manquant : ${id}`);
  }
  // sans adb : outils root/OEM indisponibles avec raison
  assert.equal(rows.find((r) => r.id === 'root_files').available, false);
  assert.match(rows.find((r) => r.id === 'root_files').reason, /adb/);
  // sans pont natif : outils AICore / AI Unit indisponibles avec raison explicite
  const aicore = rows.find((r) => r.id === 'aicore_summarize');
  assert.equal(aicore.available, false);
  assert.match(aicore.reason, /AICore non joignable|pont natif AICore/);
  const aiunit = rows.find((r) => r.id === 'aiunit_translate');
  assert.equal(aiunit.available, false);
  assert.match(aiunit.reason, /AI Unit non joignable|pont natif AI Unit/);
  // confirmation requise pour les actions root / AI Unit generique
  assert.equal(rows.find((r) => r.id === 'root_exec').confirm, true);
  assert.equal(rows.find((r) => r.id === 'root_write').confirm, true);
  assert.equal(rows.find((r) => r.id === 'aiunit_call').confirm, true);
  assert.equal(rows.find((r) => r.id === 'aicore_summarize').confirm, false);
  // statut AICore accessible meme sans pont : message explicite, pas de crash
  const st = await tools.execute('aicore_status', {});
  assert.equal(st.ok, true);
  assert.match(st.text, /AICore indisponible|pont natif/);
});

test('traitement de texte garde et garde-fou SSRF', async () => {
  const src = 'Le rendez-vous du 12 mars 2026 est fixe a 14h30 dans la salle 204.';
  const ok = checkTextOutput('rewrite', src, 'Dans la salle 204, le 12 mars 2026 a 14h30, se tiendra le rendez-vous convenu.');
  assert.equal(ok.ok, true);
  const recopy = checkTextOutput('rewrite', src, src);
  assert.equal(recopy.ok, false);
  assert.match(recopy.reason, /recopie/);
  const lost = checkTextOutput('rewrite', src, 'Un rendez-vous est prevu en mars dans une salle.');
  assert.equal(lost.ok, false);
  assert.match(lost.reason, /numerique perdu/);
  const conv = checkTextOutput('fix', 'bonjour le monde', 'Voici le texte corrige : Bonjour le monde.');
  assert.equal(conv.ok, false);
  assert.match(conv.reason, /conversationnelle/);
  assert.ok(longestCommonWordRun('un deux trois quatre', 'un deux trois quatre') === 4);
  assert.match(buildTextMessages('summarize', 'texte')[0].content, /resumes/i);

  // outil text_process : reecriture valide, puis refus si le modele recopie deux fois
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const good = await tools.execute('text_process', { mode: 'fix', text: 'Bonjour le monde' }, { complete: async () => 'Bonjour le monde.' });
  assert.equal(good.ok, true);
  assert.equal(good.text, 'Bonjour le monde.');
  const bad = await tools.execute('text_process', { mode: 'rewrite', text: 'Le grand chat noir dort sur le canape du salon depuis ce matin.' }, { complete: async () => 'Le grand chat noir dort sur le canape du salon depuis ce matin.' });
  assert.equal(bad.ok, true);
  assert.match(bad.text, /Garde-fou/);

  // SSRF : hotes/plages privees bloques avant toute requete
  for (const u of ['http://127.0.0.1/', 'http://localhost:8080/', 'http://169.254.169.254/latest/meta-data/', 'http://10.0.0.1/', 'http://192.168.1.1/', 'file:///etc/passwd', 'http://[::1]/']) {
    const v = await checkUrl(u);
    assert.equal(v.ok, false, `doit bloquer ${u}`);
  }
});

test('mode LOCAL/INTERNET/AUTO et vision image_url', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let captured = null;
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    captured = { messages, tools: availableTools.map((t) => t.id), provider };
    onDelta('ok');
    return { content: 'ok', toolCalls: [] };
  };
  const agent = new Agent({ store, tools, completeImpl: fakeComplete });
  // LOCAL : aucun outil web propose
  await agent.runMessage('', 'dernieres actualites Android 16', () => {}, { mode: 'LOCAL' });
  assert.ok(!captured.tools.some((id) => id.startsWith('web_') || id === 'tk_web_search'));
  // AUTO sans indice web : reste local mais outils web disponibles
  await agent.runMessage('', 'bonjour', () => {}, { mode: 'AUTO' });
  assert.ok(captured.tools.includes('web_research'));
  // image sans vision : note explicite, pas d image_url
  store.write('providers', { qwen4: { supportsVision: false } });
  await agent.runMessage('', 'decris', () => {}, { image: 'data:image/png;base64,AAAA' });
  const noVisionMsg = [...captured.messages].reverse().find((m) => m.role === 'user');
  assert.match(noVisionMsg.content, /Image jointe non transmise/);
  // vision activee : content array avec image_url
  store.write('providers', { qwen4: { supportsVision: true } });
  await agent.runMessage('', 'decris', () => {}, { image: 'data:image/png;base64,AAAA' });
  const visionMsg = [...captured.messages].reverse().find((m) => m.role === 'user');
  assert.ok(Array.isArray(visionMsg.content));
  assert.equal(visionMsg.content[0].type, 'text');
  assert.equal(visionMsg.content[1].type, 'image_url');
  assert.equal(visionMsg.content[1].image_url.url, 'data:image/png;base64,AAAA');
});

test('Gmail OAuth : outils conditionnels et configuration', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let rows = await tools.list();
  assert.equal(rows.find((r) => r.id === 'gmail_send').available, false);
  assert.match(rows.find((r) => r.id === 'gmail_send').reason, /Gmail non connecte/);
  assert.equal(tools.gmail.status().configured, false);
  tools.gmail.save({ clientId: 'cid', clientSecret: 'secret' });
  assert.equal(tools.gmail.status().configured, true);
  assert.equal(tools.gmail.status().connected, false);
  try { tools.gmail.authUrl(); } catch (e) { assert.fail(e.message); }
  tools.gmail.save({ refreshToken: 'r', accessToken: 'a', expiresAt: Date.now() + 3600000, email: 'test@example.com' });
  rows = await tools.list();
  assert.equal(rows.find((r) => r.id === 'gmail_send').available, true);
  assert.equal(rows.find((r) => r.id === 'gmail_send').confirm, true);
  assert.equal(tools.gmail.status().email, 'test@example.com');
});

test('MCP sortant : decouverte et appel via serveur HTTP', async () => {
  const http = await import('node:http');
  const srv = http.createServer((req, res) => {
    let b = '';
    req.on('data', (c) => (b += c));
    req.on('end', () => {
      const msg = JSON.parse(b);
      res.setHeader('Mcp-Session-Id', 'sess1');
      if (msg.method === 'initialize') {
        res.setHeader('Content-Type', 'application/json');
        return res.end(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { protocolVersion: '2025-06-18', capabilities: {}, serverInfo: { name: 'fake' } } }));
      }
      if (msg.method === 'notifications/initialized') { res.statusCode = 202; return res.end(); }
      res.setHeader('Content-Type', 'application/json');
      if (msg.method === 'tools/list') {
        return res.end(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { tools: [{ name: 'echo_tool', description: 'Echo', inputSchema: { type: 'object', properties: { text: { type: 'string' } }, required: ['text'] } }] } }));
      }
      if (msg.method === 'tools/call') {
        return res.end(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { content: [{ type: 'text', text: 'echo:' + msg.params.arguments.text }], isError: false } }));
      }
      res.end(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: {} }));
    });
  });
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  try {
    const port = srv.address().port;
    const dir = tempDir();
    const store = new JsonStore(dir);
    const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
    const rec = await tools.addMcpServer({ name: 'fake', url: `http://127.0.0.1:${port}/mcp` });
    assert.equal(rec.tools, 1);
    assert.equal(rec.error, '');
    const rows = await tools.list();
    const t = rows.find((r) => r.id.startsWith('mcp_') && r.id.endsWith('_echo_tool'));
    assert.ok(t);
    assert.equal(t.available, true);
    assert.equal(t.confirm, true);
    const res = await tools.execute(t.id, { text: 'salut' });
    assert.equal(res.ok, true);
    assert.equal(res.text, 'echo:salut');
    assert.equal(tools.removeMcpServer(rec.id), true);
    assert.equal((await tools.list()).some((r) => r.id.startsWith('mcp_')), false);
  } finally {
    await new Promise((r) => srv.close(r));
  }
});

test('outils : plugins locaux charges dynamiquement', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const pluginDir = path.join(dir, 'plugins');
  fs.mkdirSync(pluginDir, { recursive: true });
  fs.writeFileSync(
    path.join(pluginDir, 'hello.mjs'),
    "export function register({ register, store }) { register({ id: 'hello_plugin', description: 'plugin test', kind: 'plugin', confirm: false, params: {}, execute: async () => 'bonjour plugin' }); }\n",
  );
  const loaded = await tools.loadPlugins(pluginDir);
  assert.deepEqual(loaded, ['hello.mjs']);
  const res = await tools.execute('hello_plugin', {});
  assert.equal(res.ok, true);
  assert.equal(res.text, 'bonjour plugin');
});

test('HTTP : automatisations, edition et regeneration', async () => {
  const dir = tempDir();
  let lastText = '';
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    const lastUser = [...messages].reverse().find((m) => m.role === 'user')?.content || '';
    lastText = `OK ${lastUser.slice(0, 20)}`;
    onDelta(lastText);
    return { content: lastText, toolCalls: [] };
  };
  const harness = createHarness({ dataDir: dir, frontendDir: path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), '..', '..', 'frontend'), adb: noAdb, toolkit: false, bridge: false, completeImpl: fakeComplete });
  await new Promise((resolve) => harness.server.listen(0, '127.0.0.1', resolve));
  const { port } = harness.server.address();
  const base = `http://127.0.0.1:${port}`;
  const json = (pathName, method = 'GET', body) => fetch(`${base}${pathName}`, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
  try {
    const auto = await json('/api/automations', 'POST', { name: 'routine test', prompt: 'dis bonjour', intervalMinutes: 5, provider: 'qwen4' });
    assert.ok(auto.id);
    const run = await json(`/api/automations/${auto.id}/run`, 'POST');
    assert.equal(run.ok, true);
    assert.match(run.text, /OK/);
    const list = await json('/api/automations');
    assert.equal(list[0].lastResult.includes('OK'), true);
    assert.ok(list[0].lastSessionId);
    await json(`/api/automations/${auto.id}`, 'POST', { enabled: false });
    assert.equal((await json('/api/automations'))[0].enabled, false);

    const sid = (await json('/api/sessions', 'POST', { provider: 'qwen4' })).id;
    const sse = async (pathName, body) => {
      const raw = await (await fetch(`${base}${pathName}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).text();
      return raw.split('\n').filter((l) => l.startsWith('data: ')).map((l) => l.slice(6)).filter((d) => d !== '[DONE]').map((d) => JSON.parse(d));
    };
    const ev1 = await sse(`/api/sessions/${sid}/messages`, { text: 'premier' });
    assert.equal(ev1.at(-1).type, 'done');
    assert.match(ev1.at(-1).message, /OK premier/);
    await sse(`/api/sessions/${sid}/regenerate`, {});
    let session = await json(`/api/sessions/${sid}`);
    assert.equal(session.messages.filter((m) => m.role === 'assistant').length, 1);
    await sse(`/api/sessions/${sid}/edit`, { index: 0, text: 'modifie' });
    session = await json(`/api/sessions/${sid}`);
    assert.equal(session.messages[0].content, 'modifie');
    assert.match(session.messages.at(-1).content, /OK modifie/);
  } finally {
    await new Promise((resolve) => harness.server.close(resolve));
  }
});

test('HTTP : sante, sessions, memoire, SSE et confirmation', async () => {
  const dir = tempDir();
  let step = 0;
  const fakeComplete = async (provider, messages, availableTools, onDelta) => {
    step++;
    if (step === 1) return { content: '', toolCalls: [{ id: 'h1', toolId: 'memory_add', args: { text: 'via http' } }] };
    onDelta('Reponse HTTP.');
    return { content: 'Reponse HTTP.', toolCalls: [], tokensPerSecond: 7 };
  };
  const harness = createHarness({
    dataDir: dir,
    frontendDir: path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), '..', '..', 'frontend'),
    adb: noAdb, toolkit: false, bridge: false,
    completeImpl: fakeComplete,
  });
  await new Promise((resolve) => harness.server.listen(0, '127.0.0.1', resolve));
  const { port } = harness.server.address();
  const base = `http://127.0.0.1:${port}`;
  try {
    const health = await (await fetch(`${base}/api/health`)).json();
    assert.equal(health.ok, true);
    assert.equal(health.adb.ok, false);

    const created = await (await fetch(`${base}/api/sessions`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider: 'qwen4' }) })).json();
    assert.ok(created.id);

    const sse = await fetch(`${base}/api/sessions/${created.id}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'bonjour http' }),
    });
    assert.match(sse.headers.get('content-type'), /text\/event-stream/);
    const raw = await sse.text();
    const events = raw
      .split('\n')
      .filter((l) => l.startsWith('data: '))
      .map((l) => l.slice(6))
      .filter((d) => d !== '[DONE]')
      .map((d) => JSON.parse(d));
    assert.ok(events.some((e) => e.type === 'tool_end' && e.ok === true));
    assert.equal(events.at(-1).type, 'done');

    const mem = await (await fetch(`${base}/api/memory`)).json();
    assert.ok(mem.some((m) => m.text === 'via http'));

    const tools = await (await fetch(`${base}/api/tools`)).json();
    assert.ok(tools.some((t) => t.id === 'android_ui' && t.available === false));
  } finally {
    await new Promise((resolve) => harness.server.close(resolve));
  }
});

test('qualite texte : negations, conditions, noms, nombres en mots et ajouts', () => {
  const src = 'Ne confirme pas les trois commandes avant le 6 juin, sauf si Lea valide les 120 EUR.';
  // perte de negation et de condition
  assert.equal(checkTextOutput('fix', src, 'Confirme les 3 commandes avant le 6 juin, Lea valide les 120 EUR.').ok, false);
  // perte de nombre en mots (trois/trois)
  const noWordNum = checkTextOutput('rewrite', 'Trois dossiers sont prets pour le 12 mars 2026.', 'Des dossiers sont prets pour le 12 mars 2026.');
  assert.equal(noWordNum.ok, false);
  assert.match(noWordNum.reason, /numerique perdu/);
  // nom/entite perdu (Lea)
  const lostName = checkTextOutput('rewrite', src, 'Il ne faut pas confirmer trois commandes avant le 6 juin, sauf si une personne valide 120 EUR.');
  assert.equal(lostName.ok, false);
  assert.match(lostName.reason, /nom\/entite/);
  // question perdue
  assert.equal(checkTextOutput('fix', 'Peux-tu confirmer le 12 mars ?', 'Tu peux confirmer le 12 mars.').ok, false);
  // resume : ajout numerique non prouve et negation perdue
  assert.equal(checkTextOutput('summarize', 'Le delai est de 14 jours sans exception.', 'Le delai est de 14 jours, soit 21 jours au total.').ok, false);
  assert.equal(checkTextOutput('summarize', 'Ne pas envoyer le brouillon avant validation.', 'Le brouillon est pret.').ok, false);
  // traduction : conserve nombres/negation, langue anglaise attendue
  assert.equal(checkTextOutput('translate_en', 'Ne pas envoyer les 3 fichiers.', 'Do not send the 3 files.').ok, true);
  assert.equal(checkTextOutput('translate_en', 'Ne pas envoyer les 3 fichiers.', 'Envoyer les 3 fichiers.').ok, false);
  // fallback : source conservee et raison indiquee
  const tools = new ToolRegistry({ store: new JsonStore(tempDir()), adb: noAdb, toolkit: false, bridge: false, dataDir: tempDir() });
  return tools.execute('text_process', { mode: 'fix', text: src }, { complete: async () => 'Confirme tout.' }).then((r) => {
    assert.equal(r.ok, true);
    assert.match(r.text, /Garde-fou/);
    assert.match(r.text, /Texte source conserve/);
    assert.ok(r.text.includes(src));
  });
});

test('agent : journal de tache, reprise sans double effet et blocage sans progres', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let effects = 0;
  tools.register({
    id: 'write_once',
    description: 'effet de test',
    kind: 'test',
    confirm: false,
    params: { v: { type: 'string', required: true } },
    execute: async ({ v }) => { effects++; return `ecrit:${v}`; },
  });

  // 1) effet deja engage (status started) -> pas de seconde execution, avertissement
  {
    const dir2 = tempDir();
    const store2 = new JsonStore(dir2);
    const tools2 = new ToolRegistry({ store: store2, adb: noAdb, toolkit: false, bridge: false, dataDir: dir2 });
    let n = 0;
    tools2.register({ id: 'write_once', description: 'effet', kind: 'test', confirm: false, params: { v: { type: 'string', required: true } }, execute: async () => { n++; return 'ok'; } });
    const agent2 = new Agent({ store: store2, tools: tools2, completeImpl: async () => ({ content: '', toolCalls: [{ id: 'c1', toolId: 'write_once', args: { v: 'x' } }] }) });
    const s = agent2.createSession({ title: 'reprise' });
    s.task = { id: 'task_reprise', revision: 1, status: 'running', steps: [{ key: 'write_once:{"v":"x"}', callId: 'old', toolId: 'write_once', args: { v: 'x' }, status: 'started' }] };
    agent2.save(s);
    let step = 0;
    const fake = async () => {
      step++;
      if (step === 1) return { content: '', toolCalls: [{ id: 'c2', toolId: 'write_once', args: { v: 'x' } }] };
      return { content: 'Verifie.', toolCalls: [] };
    };
    agent2.completeImpl = fake;
    const events = [];
    await agent2.runMessage(s.id, 'continue', (e) => events.push(e));
    assert.equal(n, 0, 'aucun double effet apres interruption incertaine');
    assert.ok(events.some((e) => e.type === 'tool_end' && e.uncertain === true));
    const saved = agent2.getSession(s.id);
    assert.ok(saved.task.steps.some((x) => x.key === 'write_once:{"v":"x"}'));
  }

  // 2) resultat deja prouve -> reutilise sans re-executer
  {
    let step = 0;
    const agent = new Agent({ store, tools, completeImpl: async () => {
      step++;
      if (step === 1) return { content: '', toolCalls: [{ id: 'a1', toolId: 'write_once', args: { v: 'y' } }] };
      return { content: 'Fait.', toolCalls: [] };
    } });
    const sid = await agent.runMessage('', 'ecris y', () => {});
    assert.equal(effects, 1);
    const s = agent.getSession(sid);
    assert.ok(s.task.steps.find((x) => x.key === 'write_once:{"v":"y"}' && x.status === 'done' && x.ok === true));
    agent.completeImpl = async () => ({ content: '', toolCalls: [{ id: 'a2', toolId: 'write_once', args: { v: 'y' } }] });
    const events2 = [];
    // deuxieme tour : meme action -> reutilisee
    const agent2 = new Agent({ store, tools, completeImpl: async () => {
      if (!events2.some((e) => e.type === 'text')) return { content: '', toolCalls: [{ id: 'a2', toolId: 'write_once', args: { v: 'y' } }] };
      return { content: 'Deja fait.', toolCalls: [] };
    } });
    // simule un nouvel appel sur la meme session avec la boucle appelant 2 fois la meme action:
    // le premier tour doit reutiliser sans nouvelle execution
    const before = effects;
    let calls = 0;
    agent2.completeImpl = async () => {
      calls++;
      if (calls === 1) return { content: '', toolCalls: [{ id: 'a2', toolId: 'write_once', args: { v: 'y' } }] };
      return { content: 'Deja fait.', toolCalls: [] };
    };
    const ev3 = [];
    await agent2.runMessage(sid, 'refais pareil', (e) => ev3.push(e));
    assert.equal(effects, before, 'effet deja prouve non rejoue');
    assert.ok(ev3.some((e) => e.type === 'tool_end' && e.reused === true));
  }

  // 3) deux actions identiques consecutives sans progres -> blocage documente
  {
    const dir3 = tempDir();
    const store3 = new JsonStore(dir3);
    const tools3 = new ToolRegistry({ store: store3, adb: noAdb, toolkit: false, bridge: false, dataDir: dir3 });
    let q = 0;
    tools3.register({ id: 'read_x', description: 'lecture', kind: 'test', confirm: false, params: {}, available: async () => true, execute: async () => { q++; return 'x'; } });
    const agent3 = new Agent({ store: store3, tools: tools3, completeImpl: async () => ({ content: '', toolCalls: [{ id: `c${q}`, toolId: 'read_x', args: {} }] }) });
    const ev = [];
    const sid = await agent3.runMessage('', 'boucle', (e) => ev.push(e));
    assert.ok(ev.some((e) => e.type === 'error' && /Aucun progres/i.test(e.message)));
    assert.equal(agent3.getSession(sid).task.status, 'blocked');
  }
});
