// gif.js - capture one live board card as a frame sequence for docs/fanout.gif.
//
//   node scripts/gif.js --port 63161 --cdp 9333 --out out/gif --root <proj> --task T01 \
//        --py python --fan scripts/fan.py --hosts scripts/hosts.py
//
// Every pixel and every percent comes from the running board, and the three fills are driven by the
// engine itself: `hosts.py launch` + `fan.py mark --status running` take the card from ready to
// running, the test double's own handoff takes it to shipped, `fan.py done` runs the task's real
// `--verify` gate and takes it to 100. So this file cannot paint a state the loop would not show.
// The blink is the `eyblink` keyframe, scrubbed by pausing that one animation, because a 0.3 s lid
// inside a 7.4 s cycle is never caught live. The hover and slosh legs set exactly what `.card:hover`
// and `.card.slosh` set — the same trick motion.js uses — so a card that stopped animating fails this
// run instead of shipping a still frame dressed up as motion.
//
// Chrome's screenshot round-trip is ~100-200 ms, too coarse to sample a 1 s transition, so each phase
// stretches the card's own transition/animation durations with an inline style before the value
// changes, samples the slowed travel, then removes the style. Only durations are touched: the level,
// the percent, the pill, the class and the colour are all the board's.
//
// Nothing leaves the box: the board is loopback, Chrome runs on a throwaway profile, and the run
// exits 0 only when every phase produced frames with measurable motion.
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const arg = (n, d) => { const i = process.argv.indexOf(n); return i > -1 ? process.argv[i + 1] : d; };
const PORT = arg('--port', '');
const CDP = arg('--cdp', '9333');
const OUT = path.resolve(arg('--out', 'out/gif'));
const ROOT = path.resolve(arg('--root', '.'));
const TASK = arg('--task', 'T01');
const PY = arg('--py', 'python');
const FAN = arg('--fan', path.join(__dirname, 'fan.py'));
const HOSTS = arg('--hosts', path.join(__dirname, 'hosts.py'));
const SCALE = parseFloat(arg('--scale', '2'));
const PAD = parseFloat(arg('--pad', '40'));
const DELAY = parseFloat(arg('--delay', '7'));
// The double hosts.py generates reads this and holds its handoff back, which is the only reason a
// test child ever sits in the running state long enough to be photographed there.
process.env.FANOUT_MOCK_DELAY = String(DELAY);
const URL = 'http://127.0.0.1:' + PORT + '/';
fs.mkdirSync(OUT, { recursive: true });

// one lid inside the 7.4 s eyblink cycle: open, closing, shut, opening, open
const BLINK_T = [0, 6700, 6900, 6956, 7050, 7300];
// how long each phase stretches the card's own motion, and how many frames at what step
const DWELL = { ramp: 4.0, ship: 4.0, fill: 3.6, hover: 1.4, slosh: 2.6 };
const PLAN = { ramp: [6, 280], ship: [5, 280], fill: [5, 280], hover: [4, 220], slosh: [6, 190] };
const HOLD = 1200;                                       // ms of real time a hold frame represents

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
  return new Promise((res, rej) => {
    ws.addEventListener('open', () => res({ send, ws }));
    ws.addEventListener('error', () => rej(new Error('cdp socket failed on ' + CDP)));
  });
}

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

(async () => {
  const { send, ws } = await connect(await target());
  const run = async (body) => {
    const r = await send('Runtime.evaluate', { expression: '(() => {' + body + '})()', returnByValue: true });
    if (r.exceptionDetails) {
      throw new Error('page: ' + String((r.exceptionDetails.exception && r.exceptionDetails.exception.description)
        || r.exceptionDetails.text).slice(0, 300));
    }
    return r.result.value;
  };
  const json = async (body) => { const v = await run(body); return typeof v === 'string' ? JSON.parse(v) : v; };
  let n = 0;
  const frames = [];
  const shot = async (phase, facts) => {
    const r = await send('Page.captureScreenshot', { format: 'png', clip: Object.assign({ scale: SCALE }, facts.clip) });
    const file = 'g-' + String(++n).padStart(2, '0') + '-' + phase + '.png';
    fs.writeFileSync(path.join(OUT, file), Buffer.from(r.data, 'base64'));
    frames.push(Object.assign({ file, phase }, facts.facts));
    return file;
  };
  const engine = (script, argv) => { execFileSync(PY, ['-I', script].concat(argv), { cwd: ROOT, stdio: 'pipe' }); };

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Animation.enable');
  try { await send('Animation.setPlaybackRate', { playbackRate: 1 }); } catch (e) { /* optional domain */ }
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1180, deviceScaleFactor: SCALE, mobile: false });
  await send('Page.navigate', { url: URL });
  for (let i = 0; i < 80; i++) {
    if (await run('return document.querySelectorAll(".card").length') > 0) break;
    await sleep(250);
  }
  await sleep(2200);                                     // let a poll land so the jar sits at its real floor

  const pick = await json(`
    const cs=[...document.querySelectorAll('.card')];
    const hit=cs.find(e=>e.querySelector('.tid').textContent.trim()===${JSON.stringify(TASK)});
    const el=hit||cs[0];
    if(!el) return {err:'no cards on ' + ${JSON.stringify(URL)}};
    el.scrollIntoView({block:'center'});
    window.__el=el;
    const r=el.getBoundingClientRect();
    return {n:cs.length, id:el.querySelector('.tid').textContent.trim(), title:el.querySelector('.title').textContent.trim(),
      pct:parseFloat(el.querySelector('.nums b').textContent), status:el.querySelector('.pill').textContent.trim(),
      clip:{x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height)}};`);
  if (pick.err) throw new Error(pick.err);
  const sel = 'const el=window.__el;';
  const clip = pick.clip;
  // The card is shortest while it is ready. Once a child has run it gains a `note`/`said` row and the
  // dots row can wrap to a second line (`writing`, `write 0m22s`, `idle 0m05s`), so the live box grows
  // ~34 px downward — measured on the run this GIF came from. The crop is taken once at the ready box,
  // padded for that growth so every frame shares one box (no jitter in the loop), and checked at the
  // end against the *tallest* frame, not the last one: a card that outgrows the crop mid-loop fails the
  // run with the pad it needed, instead of shipping fifteen frames with their bottom border cut off.
  const readyH = clip.height;
  clip.height += PAD;
  pick.ready_height = readyH;
  const meta = { board: URL, card: pick, frames: [] };

  // the six numbers that prove a frame is the board moving, not a picture of a board
  const factExpr = sel + `
    const w=el.querySelector('.water'), rg=el.querySelector('.ring');
    return JSON.stringify({pct:parseFloat(el.querySelector('.nums b').textContent),
      waterH:w.style.height, waterPx:getComputedStyle(w).height,
      fl:getComputedStyle(el).getPropertyValue('--fl').trim(),
      p:getComputedStyle(rg).getPropertyValue('--p').trim(),
      amp:getComputedStyle(el).getPropertyValue('--amp').trim(),
      tilt:getComputedStyle(el).getPropertyValue('--tilt').trim(),
      anim:getComputedStyle(el).animationName,
      status:el.querySelector('.pill').textContent.trim(),
      cardH:Math.round(el.getBoundingClientRect().height),
      moving:el.getAnimations({subtree:true}).filter(a=>a.playState==='running').length});`;
  const facts = () => json(factExpr);
  const level = () => run(sel + `return parseFloat(el.querySelector('.nums b').textContent);`);
  const waitFor = async (want, ms) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) { if ((await level()) >= want) return true; await sleep(120); }
    return false;
  };
  const sample = async (phase, count, step) => {
    const got = [];
    for (let i = 0; i < count; i++) {
      const f = await facts();
      await shot(phase, { clip, facts: Object.assign({ ms: i * step }, f) });
      got.push(f);
      await sleep(step);
    }
    return got;
  };
  // stretch, then restore, the card's own motion. The quotes around `${sec}s` are the point: a bare
  // number is invalid JS, and an invalid transition-duration silently means "no transition".
  const slow = (sec) => run(sel + `el.style.transitionDuration='${sec}s';el.querySelector('.water').style.transitionDuration='${sec}s';return getComputedStyle(el.querySelector('.water')).transitionDuration;`);
  const fast = () => run(sel + `el.style.removeProperty('transition-duration');el.querySelector('.water').style.removeProperty('transition-duration');return 1;`);
  const slowAnim = (sec) => run(sel + `el.style.animationDuration='${sec}s';return 1;`);
  const fastAnim = () => run(sel + `el.style.removeProperty('animation-duration');return 1;`);

  // ---- phase 1: the face at rest, eyes scrubbed through one blink ----------------------------
  const eyes = sel + `const e=el.querySelector('.face .eyes'); if(!e) return 'no-eyes';
    e.style.animationDelay='0s'; window.__E=e.getAnimations(); window.__E.forEach(a=>a.pause()); return window.__E.length;`;
  if (await run(eyes) === 'no-eyes') throw new Error('the card has no .face .eyes to blink - the board changed');
  for (const t of BLINK_T) {
    await run(sel + `window.__E.forEach(a=>{a.currentTime=${t};}); return 1;`);
    await sleep(70);
    const f = await json(sel + `const e=el.querySelector('.face .eyes');
      return JSON.stringify({tr:getComputedStyle(e).transform, pct:parseFloat(el.querySelector('.nums b').textContent),
        cardH:Math.round(el.getBoundingClientRect().height)});`);
    await shot('blink', { clip, facts: Object.assign({ ms: t }, f) });
  }
  await run(sel + `window.__E.forEach(a=>{a.play();}); return 1;`);

  // ---- phase 2: ready -> running, on a child the adapter actually started --------------------
  // FANOUT_MOCK_DELAY (read by the test double hosts.py generates) holds the handoff back so the
  // card sits in the running state instead of shipping before the camera is aimed.
  const dwellRead = {};
  dwellRead.ramp = await slow(DWELL.ramp);
  engine(HOSTS, ['launch', '--task', pick.id, '--host', 'mock', '--root', ROOT]);
  engine(FAN, ['mark', '--task', pick.id, '--status', 'running',
    '--reason', 'test double alive, handoff pending', '--root', ROOT]);
  const ramped = await waitFor(20, 25000);
  const ramp = await sample('ramp', PLAN.ramp[0], PLAN.ramp[1]);
  await fast(); await sleep(700);
  await shot('ramp', { clip, facts: Object.assign({ ms: HOLD, settled: 1 }, await facts()) });

  // ---- phase 3: running -> shipped, when the double writes its handoff -----------------------
  dwellRead.ship = await slow(DWELL.ship);
  let held = 0, shipped = false;
  const ship_iters = Math.ceil((DELAY * 1000 + 25000) / 400);   // the hold, plus three board polls of slack
  for (let i = 0; i < ship_iters; i++) {                         // hold on the working jar, wave still moving
    const f = await facts();
    if (f.pct >= 80) { shipped = true; break; }
    if (i % 7 === 0) { await shot('ship', { clip, facts: Object.assign({ ms: i * 400, hold: 1 }, f) }); held++; }
    await sleep(400);
  }
  const ship = shipped ? await sample('ship', PLAN.ship[0], PLAN.ship[1]) : [];
  await fast(); await sleep(900);
  await shot('ship', { clip, facts: Object.assign({ ms: HOLD, settled: 1 }, await facts()) });

  // ---- phase 4: shipped -> done, through the task's real verify gate -------------------------
  dwellRead.fill = await slow(DWELL.fill);
  engine(FAN, ['done', '--task', pick.id, '--root', ROOT]);
  const filled = await waitFor(100, 25000);
  const fill = await sample('fill', PLAN.fill[0], PLAN.fill[1]);
  await fast(); await sleep(1300);
  await shot('fill', { clip, facts: Object.assign({ ms: HOLD, settled: 1 }, await facts()) });
  for (let i = 0; i < 30; i++) {                         // .jump lasts ~1 s; do not film it as a hover
    if (!(await run(sel + `return el.classList.contains('jump');`))) break;
    await sleep(200);
  }

  // ---- phase 5: the pointer, exactly what .card:hover sets -----------------------------------
  await run(sel + `el.style.transitionDuration='${DWELL.hover}s';return 1;`);
  await run(sel + `el.style.setProperty('--amp','1.7');el.style.setProperty('--tilt','2.1'); return 1;`);
  const hover = await sample('hover', PLAN.hover[0], PLAN.hover[1]);
  await run(sel + `el.style.removeProperty('--amp');el.style.removeProperty('--tilt');
    el.style.removeProperty('transition-duration'); return 1;`);
  await sleep(800);

  // ---- phase 6: the click slosh, the card's own damped keyframes -----------------------------
  await slowAnim(DWELL.slosh);
  await run(sel + `el.classList.remove('slosh');void el.offsetWidth;el.classList.add('slosh'); return 1;`);
  const slosh = await sample('slosh', PLAN.slosh[0], PLAN.slosh[1]);
  await fastAnim();

  const grew = await run(sel + `return Math.round(el.getBoundingClientRect().height);`);
  // the tallest the card ever got while the camera was on it, from every frame's own measurement
  const maxH = Math.max(grew, ...frames.map((f) => f.cardH || 0));
  meta.card.final_height = grew;
  meta.card.max_height = maxH;
  meta.frames = frames;
  meta.states = { ramp, ship, fill, hover, slosh, ramped, shipped, filled };
  fs.writeFileSync(path.join(OUT, 'meta.json'), JSON.stringify(meta, null, 1) + '\n');
  ws.close();

  const fails = [];
  const by = (p) => frames.filter((f) => f.phase === p);
  const spread = (a) => (a.length ? Math.max.apply(null, a) - Math.min.apply(null, a) : 0);
  const water = (a) => a.map((f) => parseFloat(f.waterPx)).filter((x) => !isNaN(x));
  const px = (a) => { const w = water(a); return w.length ? w[w.length - 1] - w[0] : 0; };

  if (!by('blink').length) fails.push('no blink frames');
  if (by('blink').every((f) => f.tr === by('blink')[0].tr)) fails.push('the eyes never moved');
  if (pick.pct >= 100) fails.push('the card was already green at ' + pick.pct + '% - nothing to fill');
  if (!ramped) fails.push('launch never reached the board: the card stayed at ' + (ramp[0] || {}).pct + '%');
  if (!ramp.some((f) => f.status === 'running')) fails.push('the pill never said running: ' + ramp.map((f) => f.status).join('/'));
  if (!(px(ramp) > 2)) fails.push('the jar did not climb while running: ' + water(ramp).join('/'));
  if (!shipped) fails.push('the double never wrote a handoff (no shipped state to film)');
  if (!(px(ship) > 2)) fails.push('the jar did not climb on ship: ' + water(ship).join('/'));
  if (!filled) fails.push('fan.py done did not reach the board: ' + (fill[0] || {}).pct + '%');
  if (fill.every((f) => parseFloat(f.fl) < 0.999)) fails.push('--fl never reached 1: the jar never filled');
  if (!(px(fill) > 2)) fails.push('the water never rose on done: ' + water(fill).join('/'));
  const last = fill[fill.length - 1];
  if (!(last && last.status === 'done')) fails.push('the card never turned done: pill=' + (last && last.status));
  if (!ramp.concat(ship, fill).some((f) => f.moving >= 1)) fails.push('no frame ever had a running animation - the fills were instant, not animated');
  const amp = hover.map((f) => parseFloat(f.amp));
  if (!(Math.max.apply(null, amp) > 1.05)) fails.push('hover did not lift --amp: ' + amp.join('/'));
  const tl = slosh.map((f) => parseFloat(f.tilt));
  if (!(spread(tl) > 1)) fails.push('the slosh never moved the crest: ' + tl.join('/'));
  if (maxH > clip.height) {
    fails.push('the crop cut the card: tallest frame=' + maxH + 'px clip=' + clip.height
      + 'px (ready=' + readyH + 'px, last=' + grew + 'px), so --pad needs '
      + Math.ceil(maxH - readyH + 8));
  }
  for (const p of ['ramp', 'ship', 'fill']) {          // a silently-unapplied duration means a flat jar
    const want = DWELL[p] + 's';
    if ((dwellRead[p] || '').indexOf(want) < 0) {
      fails.push('the ' + p + ' fill was never stretched: computed transition-duration=' + dwellRead[p]);
    }
  }

  const pcts = ['blink', 'ramp', 'ship', 'fill', 'hover', 'slosh'].map((p) => {
    const g = frames.filter((f) => f.phase === p && f.pct != null).map((f) => Math.round(f.pct));
    return p + '=' + (g.length ? g[0] + '..' + g[g.length - 1] : '0');
  });
  console.log('gif.js  card=%s title=%s start=%d%% frames=%d held=%d', pick.id, pick.title.slice(0, 40),
    Math.round(pick.pct), n, held);
  console.log('  travel ' + pcts.join(' '));
  console.log('  crop   ready=%dpx tallest=%dpx clip=%dpx pad=%d margin=%d',
    readyH, maxH, clip.height, PAD, clip.height - maxH);
  if (fails.length) { fails.forEach((f) => console.log('  FAIL ' + f)); console.log('GIF fail=' + fails.length); process.exit(1); }
  console.log('GIF fail=0');
  process.exit(0);                                       // the CDP socket keeps node alive otherwise
})().catch((e) => { console.log('GIF fail=1 ' + String(e.message).slice(0, 200)); process.exit(1); });
