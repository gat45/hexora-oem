import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { JsonStore } from '../src/store.mjs';
import { ToolRegistry } from '../src/tools.mjs';
import { Agent } from '../src/agent.mjs';
import { addMemory, activeMemory, searchMemory, formatMemoryHits, memoryCoverage, addEvidence, searchEvidence } from '../src/memory.mjs';
import { classifySource, retrievalVerdict, dedupeAttempts, nextAttemptDecision } from '../src/coverage.mjs';
import { analyzeCycles, computeSlope } from '../src/memprofile.mjs';
import { complete as providerComplete, DEFAULT_PROVIDERS, loadProviders } from '../src/providers.mjs';

function tempDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'hexora-mem-'));
}
const noAdb = { devices: async () => [], available: async () => ({ ok: false, reason: 'test sans adb' }) };

test('memoire LongMemEval : extraction, multi-session, mise a jour, temporel, abstention', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });

  // 1) extraction et provenance (sessions distinctes)
  const r1 = await tools.execute('memory_add', { text: "J'habite a Paris", source: 'session-A', session_id: 's1', valid_from: '2025-01-01' });
  assert.equal(r1.ok, true);
  const r2 = await tools.execute('memory_add', { text: 'Je prefere le the vert', source: 'session-B', session_id: 's2', valid_from: '2025-02-01' });
  assert.equal(r2.ok, true);
  // multi-session : deux faits de deux sessions retrouves ensemble
  const both = await tools.execute('memory_search', { query: 'Paris the vert' });
  assert.match(both.text, /Paris/);
  assert.match(both.text, /the vert/);
  assert.match(both.text, /session-A/);

  // 2) mise a jour de connaissance : nouveau fait remplace l'ancien dans la vue active, ancien conserve
  const r3 = await tools.execute('memory_add', { text: "J'habite a Lyon", source: 'session-C', valid_from: '2025-06-01' });
  assert.equal(r3.ok, true);
  assert.match(r3.text, /remplace #m_/);
  const act = await tools.execute('memory_search', { query: 'habite' });
  assert.match(act.text, /Lyon/);
  assert.doesNotMatch(act.text, /Paris/);
  const hist = await tools.execute('memory_search', { query: 'habite', include_history: true });
  assert.match(hist.text, /Paris/);
  assert.match(hist.text, /Lyon/);
  assert.match(hist.text, /REMPLACE par/);

  // 3) raisonnement temporel : a la date anterieure, Paris est encore valide ; apres, Lyon
  const atPast = await tools.execute('memory_search', { query: 'habite', as_of: '2025-03-01' });
  assert.match(atPast.text, /Paris/);
  assert.doesNotMatch(atPast.text, /Lyon/);
  const atNow = await tools.execute('memory_search', { query: 'habite', as_of: '2025-07-01' });
  assert.match(atNow.text, /Lyon/);
  const future = await tools.execute('memory_search', { query: 'habite', as_of: '2024-01-01' });
  assert.match(future.text, /Abstention/);

  // 4) abstention : question sans preuve -> reponse explicite, pas d'invention
  const absent = await tools.execute('memory_search', { query: 'couleur preferee voiture' });
  assert.match(absent.text, /Abstention/);
  assert.match(absent.text, /ne pas inventer|Impossible de conclure/i);

  // 5) historique auditable
  const h = await tools.execute('memory_history', {});
  assert.match(h.text, /1 actif|2 actif/);
  assert.match(h.text, /remplace/);

  // 6) registre de preuves separe : hypothese puis refutation + contradiction
  const e1 = await tools.execute('evidence_add', { claim: 'Le cache DSP est la cause unique', status: 'hypothese', source: 'audit' });
  assert.match(e1.text, /hypothese/);
  const e2 = await tools.execute('evidence_add', { claim: 'Le cache DSP est la cause unique', status: 'refutee', source: 'test 5 cycles', contradicts: 'trace handoff saine' });
  assert.match(e2.text, /refutee/);
  assert.match(e2.text, /contredit/);
  const es = await tools.execute('evidence_search', { query: 'DSP' });
  assert.match(es.text, /refutee/);
  const esAbsent = await tools.execute('evidence_search', { query: 'infrastructure quantique' });
  assert.match(esAbsent.text, /abstention/i);
});

test('memoire : migration anciens souvenirs et agent injecte seulement la vue active', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  store.write('memory', [
    { id: 'old1', text: "J'habite a Paris", source: 'modele', createdAt: Date.parse('2025-01-01') },
  ]);
  const rec = addMemory(store, { text: "J'habite a Lyon", source: 'utilisateur', validFrom: '2025-06-01' });
  assert.equal(rec.supersedes, 'old1');
  assert.equal(activeMemory(store.read('memory', [])).length, 1);
  assert.equal(memoryCoverage(store.read('memory', [])).superseded, 1);
  assert.equal(searchMemory(store.read('memory', []), 'Paris').length, 0);
  assert.match(formatMemoryHits(searchMemory(store.read('memory', []), 'Paris'), { coverage: memoryCoverage(store.read('memory', [])), query: 'Paris' }), /Abstention/);

  // injection agent : seul Lyon est dans le prompt, pas Paris
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const agent = new Agent({ store, tools, completeImpl: async (provider, messages) => {
    const sys = messages.filter((m) => m.role === 'system').map((m) => m.content).join('\n');
    if (sys.includes('Memoire locale pertinente')) {
      assert.match(sys, /Lyon/);
      assert.doesNotMatch(sys, /Paris/);
    }
    return { content: 'ok', toolCalls: [] };
  } });
  const sid = agent.createSession({}).id;
  const s = agent.getSession(sid);
  s.messages.push({ role: 'user', content: 'ou habite-je ?' });
  agent.save(s);
  await agent.runMessage(sid, 'ou habite-je ?', () => {});
});

test('couverture RAG : distinguer repertoire non charge, source absente et recherche sans resultat', () => {
  const manifest = ['docs/a.md', 'docs/b.md'];
  assert.equal(classifySource({ manifest, loadedDirs: [], source: 'docs/a.md' }).status, 'REPERTOIRE_NON_CHARGE');
  assert.equal(classifySource({ manifest, loadedDirs: ['other'], source: 'docs/a.md' }).status, 'REPERTOIRE_NON_CHARGE');
  assert.equal(classifySource({ manifest, loadedDirs: ['docs'], source: 'docs/c.md' }).status, 'SOURCE_ABSENTE');
  assert.equal(classifySource({ manifest, loadedDirs: ['docs'], source: 'docs/a.md' }).status, 'SOURCE_PRESENTE');
  assert.equal(retrievalVerdict({ manifest, loadedDirs: ['docs'], source: 'docs/a.md', hits: [] }).verdict, 'RECHERCHE_SANS_RESULTAT');
  assert.equal(retrievalVerdict({ manifest, loadedDirs: ['docs'], source: 'docs/a.md', hits: [1] }).verdict, 'RESULTAT_TROUVE');
  assert.equal(retrievalVerdict({ manifest, loadedDirs: [], source: 'docs/a.md', hits: [1] }).verdict, 'REPERTOIRE_NON_CHARGE');

  // Adaptive RAG : meme texte/moteur/profondeur = doublon, profondeur differente autorisee
  const attempts = [
    { text: 'question', engine: 'bm25', depth: 8 },
    { text: 'question', engine: 'bm25', depth: 8 },
    { text: 'question', engine: 'bm25', depth: 20 },
  ];
  assert.equal(dedupeAttempts(attempts).length, 2);
  assert.equal(nextAttemptDecision(attempts.slice(0, 1), attempts[1]).allowed, false);
  assert.equal(nextAttemptDecision(attempts.slice(0, 1), attempts[2]).allowed, true);
});

test('profil memoire : pente apres dechargement et pas de conclusion sur un pic', () => {
  assert.equal(computeSlope([100, 120, 140]), 20);
  const cycles = [1, 2, 3, 4].map((i) => ({
    pre: { time_ms: i, pss_kb: 400000, vm_rss_kb: 420000 },
    loaded: { time_ms: i, pss_kb: 900000 },
    warm: { time_ms: i, pss_kb: 980000 },
    peak: { time_ms: i, pss_kb: 1200000 },
    afterUnload: { time_ms: i, pss_kb: 410000 + i * 20000 },
  }));
  const res = analyzeCycles(cycles);
  assert.equal(res.cycles, 4);
  assert.equal(res.retentionSuspected, true);
  assert.equal(res.app_pss_kb.afterUnload.slopeKbPerCycle, 20000);
  // une seule hausse de pic sans derive apres dechargement ne suffit pas
  const stable = [1, 2, 3, 4].map((i) => ({
    pre: { pss_kb: 400000 }, loaded: { pss_kb: 900000 + i * 5000 }, peak: { pss_kb: 1200000 + i * 80000 }, afterUnload: { pss_kb: 410000 },
  }));
  assert.equal(analyzeCycles(stable).retentionSuspected, false);
});

test('agent : reponse tronquee = zero action, une retentative bornee puis arret', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let effects = 0;
  tools.register({ id: 'effet', description: 'effet', kind: 'test', confirm: false, params: {}, execute: async () => { effects++; return 'ok'; } });

  // premier appel tronque avec un appel d'outil (ignore), second appel propre -> une seule action
  let n = 0;
  const agent = new Agent({ store, tools, completeImpl: async () => {
    n++;
    if (n === 1) return { content: '', toolCalls: [{ id: 't1', toolId: 'effet', args: {} }], finishReason: 'length' };
    if (n === 2) return { content: '', toolCalls: [{ id: 't2', toolId: 'effet', args: {} }], finishReason: 'stop' };
    return { content: 'Fini.', toolCalls: [], finishReason: 'stop' };
  } });
  const ev = [];
  const sid = await agent.runMessage('', 'fais', (e) => ev.push(e));
  assert.equal(effects, 1);
  assert.ok(ev.some((e) => e.type === 'status' && /tronqu/i.test(e.message)));
  assert.equal(agent.getSession(sid).task.status, 'completed');

  // deux troncatures -> aucune action, tache bloquee
  let m = 0;
  const agent2 = new Agent({ store, tools, completeImpl: async () => {
    m++;
    return { content: '', toolCalls: [{ id: `x${m}`, toolId: 'effet', args: { v: 2 } }], finishReason: 'length' };
  } });
  const ev2 = [];
  const sid2 = await agent2.runMessage('', 'fais deux', (e) => ev2.push(e));
  assert.equal(effects, 1, 'aucune action issue d une reponse tronquee');
  assert.ok(ev2.some((e) => e.type === 'error' && /tronqu/i.test(e.message)));
  assert.equal(agent2.getSession(sid2).task.status, 'blocked');
  assert.equal(agent2.getSession(sid2).task.blockedReason, 'reponse tronquee');
});

test('agent : refus explicite = aucun nouvel effet, echeance depassee = arret', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  let effects = 0;
  tools.register({ id: 'sensible', description: 'sensible', kind: 'test', confirm: true, params: {}, execute: async () => { effects++; return 'fait'; } });
  let step = 0;
  const agent = new Agent({ store, tools, completeImpl: async () => {
    step++;
    if (step === 1) return { content: '', toolCalls: [{ id: 'c1', toolId: 'sensible', args: {} }] };
    return { content: 'ok', toolCalls: [] };
  } });
  const ev = [];
  const sid = await agent.runMessage('', 'action sensible', (e) => ev.push(e));
  assert.ok(ev.some((e) => e.type === 'confirmation'));
  // refus explicite
  const ev2 = [];
  await agent.confirm(sid, false, (e) => ev2.push(e));
  const s = agent.getSession(sid);
  assert.equal(s.task.steps.find((x) => x.toolId === 'sensible').decision, 'denied');
  // le modele re-propose la même action : refusee sans second effet
  let calls = 0;
  agent.completeImpl = async () => {
    calls++;
    if (calls === 1) return { content: '', toolCalls: [{ id: 'c2', toolId: 'sensible', args: {} }] };
    return { content: 'compris', toolCalls: [] };
  };
  const ev3 = [];
  await agent.runMessage(sid, 'recommence', (e) => ev3.push(e));
  assert.equal(effects, 0);
  assert.ok(ev3.some((e) => e.type === 'tool_end' && e.refused === true));
  assert.ok(!ev3.some((e) => e.type === 'confirmation'));

  // echeance depassee : aucune execution
  const dir2 = tempDir();
  const store2 = new JsonStore(dir2);
  const tools2 = new ToolRegistry({ store: store2, adb: noAdb, toolkit: false, bridge: false, dataDir: dir2 });
  let e2 = 0;
  tools2.register({ id: 'effet2', description: 'effet', kind: 'test', confirm: false, params: {}, execute: async () => { e2++; return 'x'; } });
  const agent2 = new Agent({ store: store2, tools: tools2, completeImpl: async () => ({ content: '', toolCalls: [{ id: 'd1', toolId: 'effet2', args: {} }] }) });
  const s2 = agent2.createSession({});
  s2.task = { id: 't', revision: 0, status: 'active', deadline: Date.now() - 1000, steps: [] };
  agent2.save(s2);
  const ev4 = [];
  await agent2.runMessage(s2.id, 'fais', (e) => ev4.push(e));
  assert.equal(e2, 0);
  assert.ok(ev4.some((e) => e.type === 'error' && /cheance/i.test(e.message)));
  assert.equal(agent2.getSession(s2.id).task.status, 'blocked');
});

test('provider Hexora Q40 : contrat strict (128 jetons, 64 Kio, role tool refuse, redirection refusee)', async () => {
  const provider = { ...DEFAULT_PROVIDERS.hexora };
  assert.equal(provider.baseUrl, 'http://127.0.0.1:8081/v1');
  let seen = null;
  const fetchOk = async (url, init) => {
    seen = { url, init, body: JSON.parse(init.body) };
    return new Response(JSON.stringify({ choices: [{ message: { content: 'ok' }, finish_reason: 'stop' }] }), { status: 200 });
  };
  const res = await providerComplete(provider, [{ role: 'user', content: 'bonjour' }], [], () => {}, { fetchImpl: fetchOk });
  assert.equal(res.content, 'ok');
  assert.equal(seen.body.max_tokens, 128);
  assert.equal(seen.init.redirect, 'error');
  assert.equal(seen.body.messages.length, 1);
  // role tool refuse explicitement
  await assert.rejects(
    () => providerComplete(provider, [{ role: 'user', content: 'x' }, { role: 'tool', content: 'y' }], [], () => {}, { fetchImpl: fetchOk }),
    /role tool/i,
  );
  // charge > 65536 octets refusee
  const huge = 'a'.repeat(66000);
  await assert.rejects(
    () => providerComplete(provider, [{ role: 'user', content: huge }], [], () => {}, { fetchImpl: fetchOk }),
    /65536/,
  );
  // tous les fournisseurs restent presents
  const store = new JsonStore(tempDir());
  assert.ok(loadProviders(store).hexora && loadProviders(store).qwen4);
  // cle API locale Qwen lue depuis le fichier prive du backend
  const keyFile = path.join(tempDir(), 'qwen_api.key');
  fs.writeFileSync(keyFile, '0123456789abcdef0123456789abcdef\n');
  process.env.HEXORA_QWEN_KEY_FILE = keyFile;
  try {
    const p = loadProviders(store).qwen4;
    assert.equal(p.apiKey, '0123456789abcdef0123456789abcdef');
  } finally {
    delete process.env.HEXORA_QWEN_KEY_FILE;
  }
});

test('mission : checkpoint persistant et rapport intermediaire attache a la tache', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const r = await tools.execute('mission_checkpoint', {
    objective: 'localiser id invalide apres reload',
    facts: 'READ_A et INVALID identiques couche 0',
    hypotheses: 'tampon non reinitialise',
    tests_done: '1 cycle stop/start',
    tests_pending: 'TOP8, hash buffers',
    contradictions: 'hypothese erreur DSP refutee (err=1 signifie OK)',
    confidence: '0.8',
    next_action: 'verifier scratch_experts apres reload',
  });
  assert.equal(r.ok, true);
  assert.match(r.text, /Checkpoint sauvegarde/);
  const st = await tools.execute('mission_status', {});
  assert.match(st.text, /localiser id invalide/);
  assert.match(st.text, /scratch_experts/);
  assert.match(st.text, /tampon non reinitialise/);

  // le checkpoint de tache est attache aux transitions paused/completed/blocked
  const agent = new Agent({ store, tools, completeImpl: async () => ({ content: 'ok', toolCalls: [] }) });
  const sid = await agent.runMessage('', 'mission simple', () => {});
  const task = agent.getSession(sid).task;
  assert.equal(task.status, 'completed');
  assert.equal(task.checkpoint.status, 'completed');
  assert.equal(typeof task.checkpoint.updatedAt, 'number');
});

test('texte : reparation par segment (phrase fautive conservee, autres phrases validees)', async () => {
  const dir = tempDir();
  const store = new JsonStore(dir);
  const tools = new ToolRegistry({ store, adb: noAdb, toolkit: false, bridge: false, dataDir: dir });
  const src = 'La reunion du 12 mars 2026 est confirmee. Ne pas envoyer le brouillon avant validation.';
  let calls = 0;
  const r = await tools.execute('text_process', { mode: 'rewrite', text: src }, { complete: async (messages) => {
    calls++;
    const sys = String(messages[0]?.content || '');
    const content = String(messages[1]?.content || '');
    if (!/segment/i.test(sys)) return 'La reunion du 12 mars 2026 est bien confirmee. Le brouillon est envoye tout de suite.';
    if (content.includes('Ne pas envoyer')) return 'Le brouillon est envoye tout de suite.'; // perd negation -> refuse
    return 'La reunion du 12 mars 2026 est bien confirmee.'; // conserve la date, transforme
  } });
  assert.equal(r.ok, true);
  assert.match(r.text, /bien confirmee/);
  assert.match(r.text, /Ne pas envoyer le brouillon avant validation/);
  assert.match(r.text, /1 phrase\(s\) conservee/);
  assert.ok(calls >= 3);
});
