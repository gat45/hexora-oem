import test from 'node:test';
import assert from 'node:assert/strict';
import {complete,DEFAULT_PROVIDERS} from '../src/providers.mjs';
import {oemState} from '../src/server.mjs';
import {completion,parseTrace} from '../../frontend/hx60.mjs';

test('HX60 · TTFT après espace et compteurs distincts',async()=>{
  const stream=[' ','Bonjour'].map(content=>'data: '+JSON.stringify({choices:[{delta:{content}}]})+'\n\n').join('')+
    'data: {"timings":{"predicted_n":32,"predicted_per_second":16,"draft_n":12,"draft_n_accepted":8,"draft_rollback_rows":4}}\n\ndata: [DONE]\n\n';
  const {metrics:m}=await complete(DEFAULT_PROVIDERS.qwen4,[{role:'user',content:'test'}],[],()=>{},{fetchImpl:async()=>new Response(stream)});
  assert.ok(Number.isFinite(m.ttft_ms));
  assert.deepEqual([m.generated,m.decode_tps,m.accepted,m.rollback],[32,16,8,4]);
  const r={stop:true,truncated:false,tokens_predicted:32,tokens:Array(32).fill(1),timings:{predicted_ms:2000,predicted_n:32}};
  assert.equal(completion(r).rate,15.5);
  assert.throws(()=>completion({...r,tokens:[1]}));
});
test('HX60 · état OEM',()=>{
  assert.equal(oemState('aicore',{code:3,state:'AVAILABLE'}).ok,true);
  assert.equal(oemState('aicore',{state:'DOWNLOADABLE'}).ok,false);
  assert.equal(oemState('aiunit',{aiunitInstalled:true,translateInstalled:true}).ok,false);
});
test('HX60 · matrice 40 couches et comparaison par rang',()=>{
  let t='HX47T1 7 160 1\nBEGIN 3 2\n';
  for(let l=0;l<40;l++){
    const s='epoch=3 layer='+l;
    t+='HX47P '+s+' arm=7 rows=2 hits=4 slots=160 bytes=0 evictions=0 wait_us=1 kernel_ns=12\n';
    for(let r=0;r<2;r++){
      t+='HX47D '+s+' row='+r+' hit=1 seed=0 fallback=0 a=1 b=4 seed_bytes=0 bytes=0 q8=1 hx59=1 transfer_ns=0 quant_ns=0\n';
      for(const j of [1,4])t+='HX47R '+s+' row='+r+' rank='+j+' id='+j+' unequal=1\n';
    }
    for(let r=0;r<2;r++)t+='ROUTE '+l+' '+r+' '+Array.from({length:8},(_,j)=>j+':'+j+':3e000000').join(' ')+'\n';
  }
  t+='END 3\n';
  assert.equal(parseTrace(t).frames[0].layers[39].rows[1].comparisons.get(4).unequal,1);
  assert.throws(()=>parseTrace(t.slice(0,-8)));
  assert.throws(()=>parseTrace(t.replace('id=4','id=5')));
});
