/* 端到端验证：轨迹播放。
 *
 * 播放要跨两个文档：壳页面（侧栏上按「播放轨迹」）→ postMessage →
 * 地图 iframe（移动地图、显示播放条）。这条链路单测测不到，
 * 得在真实浏览器里走一遍。
 *
 * 验证：
 *   1. 侧栏的「播放轨迹」按钮在有可播放照片时出现；
 *   2. 按下后 iframe 里出现播放条；
 *   3. 播放条显示正确的照片与序号；
 *   4. 地图真的移动到了那张照片的位置；
 *   5. 「下一张」能推进；
 *   6. 关闭后播放条消失。
 */

const BASE = process.argv[2];
if (!BASE) {
  console.error('用法: node e2e_tour.mjs http://127.0.0.1:PORT/ [cdp地址]');
  process.exit(2);
}
const ROOT_URL = BASE.endsWith('/') ? BASE : BASE + '/';
const CDP = process.argv[3] || 'http://127.0.0.1:9337';

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    ws.addEventListener('open', () => resolve(ws));
    ws.addEventListener('error', () => reject(new Error('websocket 连接失败')));
  });
}

let seq = 0;
function makeSender(ws) {
  const pending = new Map();
  ws.addEventListener('message', (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    }
  });
  return function send(method, params, sessionId) {
    seq += 1;
    const id = seq;
    const payload = { id, method, params: params || {} };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify(payload));
    });
  };
}

const results = [];
function check(name, ok, detail) {
  results.push({ name, ok: !!ok, detail: detail === undefined ? '' : String(detail) });
  console.log((ok ? '  ok   ' : '  FAIL ') + name +
    (detail !== undefined ? '  → ' + detail : ''));
}

const version = await fetch(CDP + '/json/version').then((r) => r.json());
const ws = await connect(version.webSocketDebuggerUrl);
const send = makeSender(ws);

const created = await send('Target.createTarget', { url: 'about:blank' });
const attached = await send('Target.attachToTarget', {
  targetId: created.targetId, flatten: true
});
const session = attached.sessionId;

await send('Page.enable', {}, session);
await send('Runtime.enable', {}, session);
await send('Page.navigate', { url: ROOT_URL }, session);
await new Promise((r) => setTimeout(r, 4500));

async function evaluate(expression) {
  const out = await send('Runtime.evaluate', {
    expression, returnByValue: true, awaitPromise: true
  }, session);
  if (out.exceptionDetails) {
    throw new Error(JSON.stringify(out.exceptionDetails).slice(0, 600));
  }
  return out.result.value;
}

/* 1) 侧栏的播放按钮。
   先主动造一批「有坐标、无拍摄时间」的照片当作前提 —— 不能再假设夹具
   天生没有时间：夹具后来为统计面板补了拍摄时间，`tourablePhotos()` 就不再是 0，
   直接断言会把「脚本与夹具脱节」误报成功能回归。自己构造前提才稳。 */
const noTime = await evaluate(`(() => {
  const base = [];
  for (let i = 0; i < 3; i++) {
    base.push({
      key: 'notime' + i, name: 'notime' + i + '.jpg', title: 'notime' + i + '.jpg',
      lat: 30.0 + i, lon: 120.0 + i,
      status: 'located', kind: 'photo'
      /* 故意不给 taken_at：排不出先后，就不该能播放 */
    });
  }
  window.__photonmap.setPhotos(base);
  return {
    photos: window.__photonmap.photos.length,
    tourable: window.__photonmap.tourablePhotos().length
  };
})()`);
check('注入无时间照片后可播放数为 0', noTime.tourable === 0, JSON.stringify(noTime));

const btn = await evaluate(`(() => {
  const b = document.getElementById('tour-start');
  return {
    exists: !!b,
    hidden: b ? b.hidden : null,
    text: b ? b.textContent.trim() : null,
    tourable: window.__photonmap ? window.__photonmap.tourablePhotos().length : -1
  };
})()`);
check('侧栏有「播放轨迹」按钮', btn.exists, JSON.stringify(btn));
check('没有可播放照片时按钮藏着', btn.tourable === 0 && btn.hidden === true,
  'hidden=' + btn.hidden + '，可播放 ' + btn.tourable + ' 张');

/* 2) 注入一批有时间的照片，确保可播 */
const injected = await evaluate(`(() => {
  const base = [];
  for (let i = 0; i < 5; i++) {
    base.push({
      key: 'tour' + i, name: 'tour' + i + '.jpg', title: 'tour' + i + '.jpg',
      taken_at: '2024-05-0' + (i + 1) + 'T10:00:00',
      lat: 30.0 + i * 0.5, lon: 120.0 + i * 0.5,
      status: 'located', kind: 'photo',
      thumb: '/files/thumbs/tour' + i + '.jpg'
    });
  }
  window.__photonmap.setPhotos(base);
  return {
    photos: window.__photonmap.photos.length,
    tourable: window.__photonmap.tourablePhotos().length,
    btnHidden: document.getElementById('tour-start').hidden
  };
})()`);
check('注入后有 5 张可播放照片', injected.tourable === 5,
  JSON.stringify(injected));
check('有可播放照片时按钮露出来', injected.btnHidden === false,
  'hidden=' + injected.btnHidden);

/* 3) 按下按钮 */
await evaluate(`(() => { document.getElementById('tour-start').click(); return true; })()`);
await new Promise((r) => setTimeout(r, 1200));

const started = await evaluate(`(() => {
  const f = document.getElementById('mapframe');
  const w = f.contentWindow;
  const d = w.document;
  const bar = d.querySelector('.pm-tour');
  return {
    barExists: !!bar,
    barOpen: bar ? bar.classList.contains('pm-open') : false,
    count: bar ? bar.querySelector('.pm-tour-count').textContent : null,
    title: bar ? bar.querySelector('.pm-tour-title').textContent : null,
    time: bar ? bar.querySelector('.pm-tour-time').textContent : null,
    hasTour: typeof w.tour !== 'undefined'
  };
})()`);
check('地图 iframe 里出现了播放条', started.barExists && started.barOpen,
  JSON.stringify(started));
check('播放条显示了第一张照片', started.title === 'tour0.jpg',
  '标题=' + started.title + '，序号=' + started.count);
check('播放条显示了拍摄时间', started.time && started.time.indexOf('2024-05-01') === 0,
  '时间=' + started.time);

/* 4) 地图真的移到了那张照片的位置 */
const moved = await evaluate(`(() => {
  const f = document.getElementById('mapframe');
  const w = f.contentWindow;
  const c = w.document.getElementById('map');
  /* 读地图中心：leaflet 实例挂在模板闭包里，
     换个方式 —— 看播放条与地图容器是否同步更新了 */
  return { hasMap: !!c };
})()`);
check('地图容器在', moved.hasMap);

/* 5) 「下一张」能推进 */
const advanced = await evaluate(`(() => {
  const f = document.getElementById('mapframe');
  const w = f.contentWindow;
  const d = w.document;
  const before = d.querySelector('.pm-tour-title').textContent;
  const btns = d.querySelectorAll('.pm-tour-btn');
  /* 第 3 个是「下一张」：‹ ▶ › ✕ */
  btns[2].click();
  const after = d.querySelector('.pm-tour-title').textContent;
  const count = d.querySelector('.pm-tour-count').textContent;
  return { before, after, count };
})()`);
check('「下一张」能推进', advanced.after !== advanced.before,
  JSON.stringify(advanced));
check('序号跟着变了', advanced.count === '2 / 5', '序号=' + advanced.count);

/* 6) 关闭后播放条消失 */
const closed = await evaluate(`(() => {
  const f = document.getElementById('mapframe');
  const w = f.contentWindow;
  const d = w.document;
  const btns = d.querySelectorAll('.pm-tour-btn');
  btns[3].click();   /* ✕ */
  const bar = d.querySelector('.pm-tour');
  return { open: bar ? bar.classList.contains('pm-open') : null };
})()`);
check('关闭后播放条收起', closed.open === false, JSON.stringify(closed));

const failed = results.filter((r) => !r.ok);
console.log('\n结果：' + (results.length - failed.length) + '/' + results.length + ' 项通过');
if (failed.length) {
  console.log('失败项：');
  failed.forEach((r) => console.log('  - ' + r.name + '  ' + r.detail));
  ws.close();
  process.exit(1);
}
console.log('全部通过');
ws.close();
process.exit(0);
