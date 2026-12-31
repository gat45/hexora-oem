function check(ok) {
  if (!ok) throw Error('Capture HX59 incomplète ou incohérente');
}

export function completion(r) {
  const t = r.timings, n = r.tokens?.length;
  check(r.stop === true && !r.truncated && n > 1 && n === t?.predicted_n &&
    n === r.tokens_predicted && r.tokens.every(x => Number.isSafeInteger(x) && x >= 0) &&
    Number.isFinite(t.predicted_ms) && t.predicted_ms > 0);
  return { n, rate: (n - 1) * 1000 / t.predicted_ms };
}

export function parseTrace(raw) {
  const lines = raw.trim().split(/\r?\n/);
  const [magic, arm, slots, cache] = lines[0].split(' ');
  check(magic === 'HX47T1' && ['6','7'].includes(arm) && cache === '1' && +slots >= 2 && +slots <= 320);
  const oracle = arm === '7', frames = [];
  let i = 1, epoch = -1;
  function event(tag, layer) {
    const [name, ...pairs] = (lines[i++] || '').split(' ');
    const d = Object.fromEntries(pairs.map(p => p.split('=')));
    check(name === tag && +d.layer === layer && +d.epoch === epoch);
    return d;
  }
  const count = v => { check(/^\d+$/.test(v) && Number.isSafeInteger(+v)); return +v; };
  while (i < lines.length) {
    const [start,e,n] = lines[i++].split(' ');
    check(start === 'BEGIN' && count(e) > epoch && ['1','2'].includes(n));
    epoch = +e;
    const layers = [];
    for (let l=0;l<40;l++) {
      const p = event('HX47P',l);
      check(p.arm === arm && p.rows === n && p.slots === slots && p.bytes === '0' && p.evictions === '0');
      const rows = [];
      for (let r=0;r<+n;r++) {
        const d = event('HX47D',l);
        check(+d.row === r && d.q8 === '1' && d.hx59 === '1' && d.bytes === '0' &&
          ['101','010','001'].includes(d.seed+d.hit+d.fallback));
        const ranks = d.hit === '1' ? [count(d.a),count(d.b)] : [];
        check(!ranks.length || (ranks[0]<ranks[1] && ranks[1]<8));
        const comparisons = new Map();
        if (oracle) for (const rank of ranks) {
          const v = event('HX47R',l);
          check(+v.row === r && +v.rank === rank);
          comparisons.set(rank,{id:count(v.id), unequal:count(v.unequal)});
        }
        rows.push({ranks, comparisons, seed:count(d.seed_bytes), quant:count(d.quant_ns), transfer:count(d.transfer_ns)});
      }
      check(count(p.hits) === rows.reduce((a,b)=>a+b.ranks.length,0));
      for (const [r,row] of rows.entries()) {
        const [tag,layer,index,...items] = (lines[i++] || '').split(' ');
        check(tag === 'ROUTE' && +layer === l && +index === r && items.length === 8);
        row.ids = items.map(s => {
          check(/^\d+:\d+:[a-f0-9]{8}$/i.test(s));
          return count(s.split(':')[0]);
        });
        check(new Set(row.ids).size === 8 && Math.max(...row.ids)<256);
        for (const [rank,v] of row.comparisons) check(row.ids[rank] === v.id);
      }
      layers.push({rows, wait:count(p.wait_us), kernel:count(p.kernel_ns)});
    }
    check(lines[i++] === 'END '+epoch);
    frames.push({epoch,layers});
  }
  check(frames.length);
  return {frames,oracle,slots};
}

export function setupProfiler() {
  const el = id => document.getElementById('hx-'+id);
  let data;
  function draw() {
    const f = data.frames[+el('frame').value];
    const r = +el('row').value;
    const table = el('grid');
    table.replaceChildren();
    let pairs=0, diff=0, wait=0, kernel=0, transfer=0, quant=0, seed=0;
    f.layers.forEach(({rows,wait:w,kernel:k},l)=>{
      const row=rows[r], tr=table.insertRow();
      wait+=w; kernel+=k;
      for (const x of rows) { transfer+=x.transfer; quant+=x.quant; seed+=x.seed; }
      if (row.ranks.length) pairs++;
      tr.insertCell().textContent='C'+l;
      row.ids.forEach((id,j)=>{
        const cell=tr.insertCell(), gpu=row.ranks.includes(j), errors=row.comparisons.get(j)?.unequal || 0;
        diff+=errors;
        cell.className=errors?'diverged':gpu?'adreno':'';
        cell.textContent=(errors?'!':gpu?'G':'')+id;
        cell.title='Rang '+j+' · Expert '+id+' · '+(gpu?'Adreno':'HTP');
      });
    });
    el('stats').textContent=(data.oracle?'Oracle · sorties HTP':'Calcul réparti · sans oracle')+
      ' · '+data.slots+' slots · '+pairs+'/40 couches avec paire GPU'+
      (data.oracle?' · '+diff+' valeurs divergentes sur '+pairs*2+' experts comparés':'');
    el('times').textContent='Lot entier · attente '+(wait/1000).toFixed(2)+' ms · copie initiale '+(seed/1048576).toFixed(1)+' Mio'+
      (data.oracle?' · kernels '+(kernel/1e6).toFixed(2)+' ms dont Q8 '+(quant/1e6).toFixed(2)+' ms · transferts '+(transfer/1e6).toFixed(2)+' ms':' · profilage désactivé');
  }
  el('row').onchange=draw;
  el('frame').onchange=()=>{
    el('row').replaceChildren(...data.frames[+el('frame').value].layers[0].rows.map((_,r)=>new Option('Ligne '+r,r)));
    draw();
  };
  for (const kind of ['trace','response']) el(kind).onchange=async e=>{
    const file=e.target.files[0];
    if(!file)return;
    const status=el(kind==='trace'?'status':'rate');
    if(kind==='trace')el('result').hidden=true;
    status.textContent='Lecture…';
    e.target.disabled=true;
    try {
      check(file.size<=32*1024*1024);
      const raw=await file.text();
      if(kind==='response'){
        const {n,rate}=completion(JSON.parse(raw));
        status.textContent=n+' tokens finaux · '+rate.toFixed(2)+' tok/s validés';
      } else {
        data=parseTrace(raw);
        el('frame').replaceChildren(...data.frames.map((f,i)=>new Option('Époque '+f.epoch,i)));
        el('frame').onchange();
        el('result').hidden=false;
        status.textContent=file.name;
      }
    } catch { status.textContent='Fichier incompatible ou incomplet (32 Mio maximum).'; }
    finally { e.target.disabled=false; }
  };
}
