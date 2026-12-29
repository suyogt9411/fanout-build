// motion.js - photograph the jar in four states and assert the interaction actually works.
//
// Drives a headless Chrome over CDP against the live monitor, so the numbers on the card are the real
// run state. It exists because the chat's in-app Browser cannot screenshot a hidden surface, and
// because a static snapshot cannot prove that hover/click move the water or that a finished slosh
// leaves the card alone (the entrance animation used to replay: opacity 0 plus a 12px jump).
//
//   chrome --headless=new --remote-debugging-port=9333 about:blank &      # or let snap.py's caller start it
//   node motion.js --port 63161 --out .        # -> f1..f5.png, facts.json, exit 0 = MOTION fail=0
const fs = require('fs');
const path = require('path');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const arg = (n, d) => { const i = process.argv.indexOf(n); return i > -1 ? process.argv[i + 1] : d; };
const PORT = arg('--port', '');
const URL = arg('--board', PORT ? 'http://127.0.0.1:' + PORT + '/' : 'http://127.0.0.1:63161/');
const CDP = arg('--cdp', '9333');
const OUT = path.resolve(arg('--out', __dirname));
fs.mkdirSync(OUT, { recursive: true });

async function target() {
  for (let i = 0; i < 40; i++) {
    try {
      const list = await (await fetch('http://127.0.0.1:' + CDP + '/json/list')).json();
      const p = list.find((t) => t.type === 'page');
      if (p) return p.webSocketDebuggerUrl;
    } catch (e) { /* chrome not listening yet */ }
    await sleep(250);
  }
  throw new Error('no CDP page target on ' + CDP + ' - start chrome with --remote-debugging-port=' + CDP);
}

function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pending = new Map();
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? rej(new Error(m.error.message)) : res(m.result);
    }
  });
  const send = (method, params = {}) => new Promise((res, rej) => {
    const n = ++id;
    pending.set(n, { res, rej });
    ws.send(JSON.stringify({ id: n, method, params }));
  });
  return new Promise((res) => ws.addEventListener('open', () => res({ send })));
}

(async () => {
  const { send } = await connect(await target());
  // every page call runs inside an IIFE and surfaces page exceptions instead of returning undefined
  const run = async (body) => {
    const r = await send('Runtime.evaluate', { expression: '(() => {' + body + '})()', returnByValue: true });
    if (r.exceptionDetails) {
      throw new Error('page: ' + String((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text).slice(0, 300));
    }
    return r.result.value;
  };
  const json = async (body) => { const v = await run(body); return typeof v === 'string' ? JSON.parse(v) : v; };
  const shot = async (file, clip) => {
    const r = await send('Page.captureScreenshot', { format: 'png', clip: Object.assign({ scale: 1 }, clip) });
    const buf = Buffer.from(r.data, 'base64');
    fs.writeFileSync(path.join(OUT, file), buf);
    return buf;
  };

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1180, deviceScaleFactor: 2, mobile: false });
  await send('Page.navigate', { url: URL });
  for (let i = 0; i < 60; i++) {
    if (await run('return document.querySelectorAll(".card").length') > 0) break;
    await sleep(300);
  }
  await sleep(2500);   // let the poll land and the fill transition settle

  // prefer a partly-filled card: the crest is only legible where the jar is not full or empty
  const p = await json(`
    const cs=[...document.querySelectorAll('.card')];
    const rows=cs.map((el,i)=>({i, id:el.querySelector('.tid').textContent.trim(),
      pct:parseFloat(el.querySelector('.nums b').textContent), r:el.getBoundingClientRect()}));
    rows.sort((a,b)=>(a.pct<=0||a.pct>=100?1:0)-(b.pct<=0||b.pct>=100?1:0)||a.pct-b.pct);
    const t=rows[0];
    return {n:cs.length, all:rows.map(r=>r.id+':'+r.pct), pick:t.id, pct:t.pct, idx:t.i};`);
  const sel = `const el=[...document.querySelectorAll('.card')][${p.idx}];`;
  await run(sel + `el.scrollIntoView({block:'center'}); return 1;`);   // or the clip lands on blank pixels
  await sleep(400);
  const box = await json(sel + `const r=el.getBoundingClientRect(); return {x:r.x,y:r.y,width:r.width,height:r.height};`);
  const clip = { x: Math.round(box.x), y: Math.round(box.y), width: Math.round(box.width), height: Math.round(box.height) };
  const probe = `return JSON.stringify({amp:getComputedStyle(el).getPropertyValue('--amp').trim(),
    tilt:getComputedStyle(el).getPropertyValue('--tilt').trim(),
    wv:getComputedStyle(el.querySelector('.wv')).transform,
    waterH:el.querySelector('.water').style.height,
    fl:getComputedStyle(el).getPropertyValue('--fl').trim(),
    ink:getComputedStyle(el).getPropertyValue('--ink').trim(),
    hue:getComputedStyle(el).getPropertyValue('--hue').trim(),
    cls:el.className, anim:getComputedStyle(el).animationName, opacity:getComputedStyle(el).opacity});`;
  const facts = { board: URL, cards: p.n, pick: p.pick, pct: p.pct, box: box, all: p.all, states: {} };
  const png = {};

  facts.states.idle = await json(sel + probe);
  png.idle = await shot('f1-idle.png', clip);

  // hover: set exactly what the .card:hover rule sets
  await run(sel + `el.style.setProperty('--amp','1.7');el.style.setProperty('--tilt','2.1');`);
  await sleep(600);
  facts.states.hover = await json(sel + probe);
  png.hover = await shot('f2-hover.png', clip);

  // slosh: the real click path, photographed at 300ms and 750ms into the damped keyframes
  await run(sel + `el.style.removeProperty('--amp');el.style.removeProperty('--tilt');
    el.classList.remove('slosh');void el.offsetWidth;el.classList.add('slosh'); return 1;`);
  await sleep(300);
  facts.states.slosh300 = await json(sel + probe);
  png.slosh = await shot('f3-slosh.png', clip);
  await sleep(450);
  facts.states.slosh750 = await json(sel + probe);
  await shot('f4-slosh-late.png', clip);
  await shot('f5-detail.png', { x: clip.x, y: clip.y, width: Math.min(clip.width, 400), height: 130, scale: 2.5 });

  // after the slosh: the card must sit still, not re-play its entrance
  await sleep(900);
  facts.states.after = await json(sel + probe);

  // legibility against the pixels actually behind each glyph: the pill's own plate, else the water
  // gradient sampled at that height (Chrome reports the used rgb() stops), else the bare panel.
  facts.contrast = await json(`
    const el=[...document.querySelectorAll('.card')][${p.idx}];
    const lin=v=>v<=0.04045?v/12.92:Math.pow((v+0.055)/1.055,2.4);
    const L=c=>0.2126*lin(c[0])+0.7152*lin(c[1])+0.0722*lin(c[2]);
    const PANEL=[15/255,22/255,34/255];
    const w=el.querySelector('.water'), wr=w.getBoundingClientRect();
    const gi=getComputedStyle(w);
    const stops=[];
    (gi.backgroundImage.match(/rgba?\\(([^)]+)\\)([^,)]*)/g)||[]).forEach(s=>{
      const n=s.match(/[\\d.]+/g); if(!n) return;
      const col=[+n[0],+n[1],+n[2]].map(v=>v/255);
      const pct=/([\\d.]+)%/.exec(s); stops.push({p:pct?+pct[1]/100:(stops.length?1:0),c:col});
    });
    stops.sort((a,b)=>a.p-b.p);
    const liquid=f=>{ if(!stops.length) return PANEL;
      if(f<=stops[0].p) return stops[0].c;
      for(let i=1;i<stops.length;i++){ if(f<=stops[i].p){const a=stops[i-1],b=stops[i],k=(f-a.p)/(b.p-a.p||1);
        return a.c.map((v,j)=>v+(b.c[j]-v)*k);} }
      return stops[stops.length-1].c; };
    const out=[];
    for(const s of el.querySelectorAll('.title,.tid,.nums b,.nums em,.nums .r,.meta>div,.pill,.dot')){
      const st=getComputedStyle(s), m=st.color.match(/[\\d.]+/g); if(!m) continue;
      const r=s.getBoundingClientRect(), cy=r.y+r.height/2;
      let bg=null;
      const own=st.backgroundColor.match(/[\\d.]+/g);
      if(own && !(own.length>3 && +own[3]<0.9) && +own[0]+ +own[1]+ +own[2] > 0) bg=own.slice(0,3).map(v=>+v/255);
      if(!bg){ const f=(cy-wr.y)/wr.height; bg=(cy>=wr.y&&cy<=wr.bottom)?liquid(f):PANEL; }
      const fg=m.slice(0,3).map(v=>+v/255), a=m.length>3?+m[3]:1;
      const mix=fg.map((v,i)=>a*v+(1-a)*bg[i]);
      const l1=L(mix), l2=L(bg);
      out.push({slot:(s.className.split(' ')[0]||s.tagName.toLowerCase()), color:st.color,
        bg:bg.map(v=>Math.round(v*255)).join(','),
        ratio:+(((Math.max(l1,l2)+0.05)/(Math.min(l1,l2)+0.05)).toFixed(2)), px:st.fontSize});
    }
    return JSON.stringify({water:gi.backgroundImage.slice(0,160), stops:stops.length, rows:out});`);

  const f = facts.states, fails = [];
  const num = (x) => parseFloat(x);
  if (!(facts.cards > 0)) fails.push('no cards rendered at ' + URL);
  if (!(num(f.hover.amp) > 1.05 && num(f.hover.tilt) > 0.5)) fails.push('hover did not lift --amp/--tilt: ' + f.hover.amp + '/' + f.hover.tilt);
  if (f.hover.wv === f.idle.wv) fails.push('.wv transform unchanged on hover');
  if (png.hover.equals(png.idle)) fails.push('hover frame is byte-identical to idle');
  if (f.slosh300.anim !== 'slosh') fails.push('click did not start the slosh animation (got ' + f.slosh300.anim + ')');
  if (!(num(f.slosh300.amp) > 1 && num(f.slosh300.amp) < 2.6)) fails.push('slosh amp out of range: ' + f.slosh300.amp);
  if (f.after.anim === 'pop') fails.push('entrance animation replayed after the slosh - [data-pop] guard is gone');
  if (num(f.after.opacity) < 0.99) fails.push('card is invisible after the slosh: opacity ' + f.after.opacity);
  if (!f.idle.ink || !/%/.test(f.idle.ink)) fails.push('inkFor() did not publish --ink');
  if (facts.contrast.stops !== 3) fails.push('water gradient has ' + facts.contrast.stops + ' stops, expected 3');
  const worst = facts.contrast.rows.reduce((a, r) => (r.ratio < a.ratio ? r : a), { ratio: 99 });
  if (worst.ratio < 4.5) fails.push('text ' + worst.slot + ' at ' + worst.ratio + ':1 on ' + worst.bg + ' < 4.5');
  facts.worst = worst;
  fs.writeFileSync(path.join(OUT, 'facts.json'), JSON.stringify(facts, null, 1));

  console.log(`motion.js  ${URL}  card ${facts.pick} at ${facts.pct}%  (${facts.cards} cards)`);
  console.log(`  idle   amp ${f.idle.amp} tilt ${f.idle.tilt}   wv ${f.idle.wv}`);
  console.log(`  hover  amp ${f.hover.amp} tilt ${f.hover.tilt}   wv ${f.hover.wv}`);
  console.log(`  slosh  amp ${f.slosh300.amp} tilt ${f.slosh300.tilt} anim ${f.slosh300.anim}`
    + `   after: anim ${f.after.anim} opacity ${f.after.opacity}`);
  console.log(`  liquid ${facts.contrast.water}`);
  console.log(`  worst text ${worst.slot} ${worst.ratio}:1 on rgb(${worst.bg})  (${facts.contrast.rows.length} slots)`);
  console.log(`MOTION fail=${fails.length}${fails.length ? '' : '   frames written to ' + OUT}`);
  for (const x of fails) console.log('   FAIL ' + x);
  process.exit(fails.length ? 1 : 0);
})().catch((e) => { console.error('MOTION fail=1\n   ' + e.message); process.exit(1); });
