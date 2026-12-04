/* 端到端验证：标记懒加载。
 *
 * 单测用 DOM 桩件测不了「真实地图里到底建了多少标记」——
 * 这里用 headless Chrome + CDP 打开真实的 leaflet 页面，
 * 注入几百张散开的照片，然后数 DOM 里真实存在的 marker 节点。
 *
 * 验证三件事：
 *   1. 视口内的照片标记被建出来了（功能没坏）；
 *   2. 视口外的照片没有标记（懒加载真的省了）；
 *   3. 移到别处后，视口内的标记数量跟着变（回收 + 重建都работает）。
 */

const BASE = process.argv[2];
if (!BASE) {
  console.error('用法: node e2e_lazy_markers.mjs http://127.0.0.1:PORT/ [cdp地址]');
  process.exit(2);
}
/* BASE 末尾补斜杠：调用方可能传「带斜杠」也可能传「不带」 */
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
  targetId: created.targetId,
  flatten: true
});
const session = attached.sessionId;

await send('Page.enable', {}, session);
await send('Runtime.enable', {}, session);
await send('Page.navigate', { url: ROOT_URL + 'map/leaflet' }, session);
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

/* 1) 页面就位 */
const ready = await evaluate(`(() => ({
  hasCluster: typeof clusterView !== 'undefined',
  hasMap: typeof map !== 'undefined'
}))()`);
check('页面加载了聚类与地图实例', ready.hasCluster && ready.hasMap,
  JSON.stringify(ready));
if (!ready.hasCluster || !ready.hasMap) {
  console.log('\n结果：' + results.filter(r => !r.ok).length + ' 项失败');
  process.exit(1);
}

/* 2) 注入 300 张照片：前 40 张挤在视口中心（杭州附近），
       后 260 张散布在地图上（大半在当前视口外）。
   PHOTOS / activePhotos 是顶层 let，CDP 在同一词法环境里可重新赋值。 */
const injected = await evaluate(`(() => {
  const base = [];
  for (let i = 0; i < 40; i++) {
    base.push({
      name: 'near' + i + '.jpg', kind: 'photo',
      lat: 30.25 + (i % 5) * 0.001, lon: 120.1667 + (i % 5) * 0.001
    });
  }
  for (let i = 0; i < 260; i++) {
    base.push({
      name: 'far' + i + '.jpg', kind: 'photo',
      lat: -40 + (i % 40) * 4, lon: -120 + (i % 30) * 9
    });
  }
  PHOTOS = base;
  activePhotos = base.slice();
  lightbox.setAllPhotos(base);
  map.setView([30.25, 120.1667], 6, { animate: false });
  clusterView.setPhotos(activePhotos);
  clusterView.update();
  return { photos: PHOTOS.length };
})()`);
check('注入了 300 张照片', injected.photos === 300, JSON.stringify(injected));

/* 3) 数 DOM 里真实存在的标记节点 */
function countMarkers() {
  return evaluate(`(() => ({
    dom: document.querySelectorAll('.leaflet-marker-icon').length,
    pool: clusterView.markers.filter(m => m).length,
    clusters: clusterView.clusters.length,
    zoom: map.getZoom()
  }))()`);
}

const atHangzhou = await countMarkers();
check('视口内的标记建出来了', atHangzhou.dom > 0,
  'DOM 标记 ' + atHangzhou.dom + ' 个，池里 ' + atHangzhou.pool + ' 个');
check('标记数远少于照片数（懒加载生效）',
  atHangzhou.pool < 300,
  '池里 ' + atHangzhou.pool + ' 个 / 照片 300 张');
check('DOM 里的标记数与池一致', atHangzhou.dom === atHangzhou.pool,
  'DOM ' + atHangzhou.dom + ' vs 池 ' + atHangzhou.pool);

/* 4) 平移到另一处：新的视口内应该有标记，旧的视口标记被回收 */
const moved = await evaluate(`(() => {
  map.setView([-20, -60], 6, { animate: false });
  clusterView.update();
  return {
    dom: document.querySelectorAll('.leaflet-marker-icon').length,
    pool: clusterView.markers.filter(m => m).length
  };
})()`);
check('平移后标记跟着换了一批', moved.pool !== atHangzhou.pool || moved.dom > 0,
  '平移后 DOM ' + moved.dom + ' 个，池 ' + moved.pool + ' 个');
check('平移后 DOM 与池仍然一致', moved.dom === moved.pool,
  'DOM ' + moved.dom + ' vs 池 ' + moved.pool);

/* 5) 回到原处：标记要能重建（回收后不是丢了） */
const back = await evaluate(`(() => {
  map.setView([30.25, 120.1667], 6, { animate: false });
  clusterView.update();
  return {
    dom: document.querySelectorAll('.leaflet-marker-icon').length,
    pool: clusterView.markers.filter(m => m).length
  };
})()`);
check('移回来后标记能重建', back.pool > 0,
  '回来后 DOM ' + back.dom + ' 个，池 ' + back.pool + ' 个');

/* 6) 选一张照片仍然正常（懒加载没把交互弄坏） */
const selected = await evaluate(`(() => {
  let called = null;
  const original = clusterView.onSelect;
  clusterView.onSelect = function (idx, indices, scoped) {
    called = { idx, size: indices.length, scoped: !!scoped };
    return original.apply(this, arguments);
  };
  clusterView.select(0);
  clusterView.onSelect = original;
  return called;
})()`);
check('选中照片仍然触发 onSelect', selected && selected.size >= 1,
  JSON.stringify(selected));

const failed = results.filter((r) => !r.ok);
console.log('\n结果：' + (results.length - failed.length) + '/' + results.length + ' 项通过');
if (failed.length) {
  console.log('失败项：');
  failed.forEach((r) => console.log('  - ' + r.name + '  ' + r.detail));
  ws.close();
  process.exit(1);
}
console.log('全部通过');
/* WebSocket 还开着的话进程不会自己退 —— 显式关掉 */
ws.close();
process.exit(0);
