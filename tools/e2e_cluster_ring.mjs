/* 端到端验证：放大后共点照片散成一圈时，点其中一张，上一张/下一张只在圈内循环。
 *
 * 用 headless Chrome + CDP 打开真实的 leaflet 页面（源码模板，不是旧构建），
 * 页面里的 clusterView / lightbox 都是真实实例。这里不依赖瓦片加载（那张
 * 假 tile 地址本来就加载失败），只验证交互逻辑：
 *   1. 把地图放大到 SPIDER_ZOOM 以上，让共点簇散成一圈；
 *   2. 找到散开的簇，点其中一张（用 marker 的点击回调，等价于真实点击）；
 *   3. 看灯箱的照片集是不是只有这一圈，计数器是不是这一圈的长度；
 *   4. 连点下一张 / 上一张，页码是否在这一圈内循环，绝不跳到圈外。
 */

const BASE = process.argv[2];
if (!BASE) {
  console.error('用法: node e2e_cluster_ring.mjs http://127.0.0.1:PORT [cdp地址]');
  process.exit(2);
}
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
  targetId: created.targetId,
  flatten: true
});
const session = attached.sessionId;

await send('Page.enable', {}, session);
await send('Runtime.enable', {}, session);
await send('Page.navigate', { url: BASE + 'map/leaflet' }, session);
await new Promise((r) => setTimeout(r, 3500));

async function evaluate(expression) {
  const out = await send('Runtime.evaluate', {
    expression, returnByValue: true, awaitPromise: true
  }, session);
  if (out.exceptionDetails) {
    throw new Error(JSON.stringify(out.exceptionDetails).slice(0, 600));
  }
  return out.result.value;
}

/* 1) 页面里要有真实实例，且照片数够形成一个共点簇 */
const ready = await evaluate(`(() => ({
  hasCluster: typeof clusterView !== 'undefined',
  hasLightbox: typeof lightbox !== 'undefined',
  photos: (typeof PHOTOS !== 'undefined') ? PHOTOS.length : -1,
  names: (typeof PHOTOS !== 'undefined') ? PHOTOS.slice(0, 4).map(p => p.name) : []
}))()`);
check('页面加载了聚类与灯箱实例', ready.hasCluster && ready.hasLightbox,
  JSON.stringify(ready));
check('测试照片已就位', ready.photos >= 3, '照片 ' + ready.photos + ' 张');

/* 2) 注入专用数据：3 张共点 + 2 张远处。
   页面自带的测试照片全部同坐标且 86 张，超过 SPIDER_MAX=16 不会散圈。
   PHOTOS / activePhotos 都是顶层 let，CDP 在同一全局词法环境里可重新赋值。 */
const injected = await evaluate(`(() => {
  const base = [
    { name: 'ring0.jpg', kind: 'photo', lat: 30.25, lon: 120.1667 },
    { name: 'ring1.jpg', kind: 'photo', lat: 30.25, lon: 120.1667 },
    { name: 'ring2.jpg', kind: 'photo', lat: 30.25, lon: 120.1667 },
    { name: 'far0.jpg', kind: 'photo', lat: 31.5, lon: 122.5 },
    { name: 'far1.jpg', kind: 'photo', lat: 32.5, lon: 123.5 }
  ];
  PHOTOS = base;
  activePhotos = base.slice();
  lightbox.setAllPhotos(base);
  clusterView.setPhotos(activePhotos);
  return { photos: PHOTOS.length, active: activePhotos.length };
})()`);
check('注入了共点照片组', injected.photos === 5 && injected.active === 5,
  JSON.stringify(injected));

/* 3) 放大到 17 级（SPIDER_ZOOM=15），强制重算聚类 */
const zoomed = await evaluate(`(() => {
  const first = PHOTOS.find(p => typeof p.lat === 'number' && typeof p.lon === 'number');
  if (!first) return null;
  map.setView([first.lat, first.lon], 17, { animate: false });
  clusterView.update();
  return { zoom: map.getZoom(), clusters: clusterView.clusters.map(c => ({
    size: c.size, spidered: !!c.spidered, indices: c.indices.slice()
  })) };
})()`);
check('地图已放大到散圈级别', zoomed && zoomed.zoom >= 15,
  'zoom=' + (zoomed && zoomed.zoom));

const ring = zoomed && zoomed.clusters.find((c) => c.spidered && c.size >= 3);
check('共点照片散成了一圈', !!ring,
  ring ? ('圈内 ' + ring.size + ' 张，下标 ' + ring.indices.join(',')) : '没有 spidered 簇');

if (ring) {
  /* 3) 点圈内第一张：走真实 marker 点击回调 → select() → onSelect() */
  const opened = await evaluate(`(() => {
    const idx = ${ring.indices[0]};
    clusterView.select(idx);
    return {
      photos: lightbox.photos.length,
      all: lightbox.allPhotos.length,
      index: lightbox.index,
      counter: lightbox.counter.textContent,
      open: lightbox.el.classList.contains('pm-open')
    };
  })()`);
  check('圈内点击只把这一圈装进灯箱', opened.photos === ring.size,
    '灯箱 ' + opened.photos + ' 张 / 全图 ' + opened.all + ' 张');
  check('灯箱确实打开了', opened.open, 'counter=' + opened.counter);

  /* 4) 连点下一张：页码只在 0..size-1 之间循环 */
  const walk = await evaluate(`(() => {
    const size = lightbox.photos.length;
    const seen = [];
    const counters = [];
    for (let k = 0; k < size + 2; k++) {
      seen.push(lightbox.index);
      counters.push(lightbox.counter.textContent);
      lightbox.step(1);
    }
    return { size, seen, counters };
  })()`);
  check('下一张始终停在圈内',
    walk.seen.every((i) => i >= 0 && i < walk.size),
    '访问序列 ' + walk.seen.join('→') + '（圈内 ' + walk.size + ' 张）');
  check('下一张走到末尾会回到圈内第一张',
    walk.seen[walk.size] === walk.seen[0],
    '第 ' + (walk.size + 1) + ' 次=' + walk.seen[walk.size]);
  check('计数器分母等于圈内张数',
    walk.counters.every((c) => c.endsWith('/ ' + walk.size)),
    walk.counters.slice(0, 3).join(' | '));

  /* 5) 反向：上一张同样不出圈 */
  const back = await evaluate(`(() => {
    const size = lightbox.photos.length;
    lightbox.setPhotos(lightbox.photos.slice(), 0);
    const seen = [];
    for (let k = 0; k < size + 2; k++) {
      seen.push(lightbox.index);
      lightbox.step(-1);
    }
    return { size, seen };
  })()`);
  check('上一张始终停在圈内',
    back.seen.every((i) => i >= 0 && i < back.size),
    '访问序列 ' + back.seen.join('→'));
  check('上一张走到开头会回到圈内最后一张',
    back.seen[1] === back.size - 1 && back.seen[back.size] === back.seen[0],
    '访问序列 ' + back.seen.join('→'));
}

/* 6) 关掉灯箱后从侧栏点单张，仍应打开完整图集（不能残留圈内子集） */
const afterClose = await evaluate(`(() => {
  lightbox.close();
  /* 侧栏第一项对应 PHOTOS[0]，open() 会重置为完整图集 */
  const anyIdx = 0;
  lightbox.open(anyIdx);
  return { photos: lightbox.photos.length, all: lightbox.allPhotos.length };
})()`);
check('关灯箱后重新打开恢复完整图集',
  afterClose.photos === afterClose.all,
  '灯箱 ' + afterClose.photos + ' 张 / 全图 ' + afterClose.all + ' 张');

ws.close();
const passed = results.filter((r) => r.ok).length;
console.log('\n通过 ' + passed + '/' + results.length);
process.exitCode = passed === results.length ? 0 : 1;
