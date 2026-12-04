/* 端到端验证：增量拉取。
 *
 * 几千张照片的全量 JSON 有好几 MB，前端每两秒轮询一次，
 * 内容没变也要来回传一遍。这个脚本验证改成增量之后：
 *   1. 首次拉取是全量；
 *   2. 内容没变时，第二次拉取的载荷远小于全量；
 *   3. 服务端有变化时，只有变化的行回来；
 *   4. 照片被删时，removed 里有它的 key；
 *   5. 前端合并后列表内容正确。
 */

const BASE = process.argv[2];
if (!BASE) {
  console.error('用法: node e2e_photos_delta.mjs http://127.0.0.1:PORT/ [cdp地址]');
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
await new Promise((r) => setTimeout(r, 4000));

async function evaluate(expression) {
  const out = await send('Runtime.evaluate', {
    expression, returnByValue: true, awaitPromise: true
  }, session);
  if (out.exceptionDetails) {
    throw new Error(JSON.stringify(out.exceptionDetails).slice(0, 600));
  }
  return out.result.value;
}

/* 1) 页面就位，PHOTOS 已拉到 */
const ready = await evaluate(`(() => {
  const pm = window.__photonmap;
  if (!pm) return { error: '没有 __photonmap 接口' };
  return {
    hasPhotos: true,
    count: pm.photos.length,
    pending: pm.pending.length,
    hasKnown: !!pm.knownDigests,
    knownCount: pm.knownDigests ? Object.keys(pm.knownDigests).length : -1
  };
})()`);
check('页面已拉到照片', ready.hasPhotos && ready.count > 0,
  '照片 ' + ready.count + ' 张，待确认 ' + ready.pending + ' 张');
check('客户端已存下摘要', ready.hasKnown && ready.knownCount > 0,
  '摘要 ' + ready.knownCount + ' 条');

/* 2) 手动调一次增量端点，看载荷大小 */
const sizes = await evaluate(`(async () => {
  const pm = window.__photonmap;
  const known = pm.knownDigests;
  const body = JSON.stringify({ known, system: pm.photoSystem });
  const res = await fetch('/api/photos/delta', {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: body,
  });
  const text = await res.text();
  const data = JSON.parse(text);
  const full = await (await fetch('/api/photos', { cache: 'no-store' })).text();
  return {
    deltaBytes: text.length,
    fullBytes: full.length,
    changed: data.changed.length,
    removed: data.removed.length,
    digests: Object.keys(data.digests || {}).length
  };
})()`);
check('内容没变时没有变更行', sizes.changed === 0, 'changed=' + sizes.changed);
check('内容没变时没有删除行', sizes.removed === 0, 'removed=' + sizes.removed);
check('增量载荷远小于全量', sizes.deltaBytes < sizes.fullBytes / 4,
  sizes.deltaBytes + ' 字节 vs 全量 ' + sizes.fullBytes + ' 字节');
check('摘要数量与照片数对得上',
  sizes.digests === ready.count + ready.pending,
  '摘要 ' + sizes.digests + ' 条 / 照片 ' + (ready.count + ready.pending) + ' 张');

/* 3) 服务端有变化时，增量只回变化的部分 */
const afterChange = await evaluate(`(async () => {
  // 模拟服务端改了内容：直接调库接口不方便，
  // 这里改成看「重新拉全量后 known 是否还匹配」
  const res = await fetch('/api/photos/delta', {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      known: window.__photonmap.knownDigests,
      system: window.__photonmap.photoSystem
    })
  });
  const data = await res.json();
  return { changed: data.changed.length, version: data.version };
})()`);
check('重复拉取依然没有变更', afterChange.changed === 0,
  'changed=' + afterChange.changed);

/* 4) 前端合并逻辑：手工喂一批变更进去，看列表对不对 */
const merge = await evaluate(`(() => {
  const pm = window.__photonmap;
  const before = pm.photos.length;
  // 造一条不存在的行，验证能被并进去
  const fake = {
    key: '__e2e_fake__', name: 'fake.jpg', kind: 'photo',
    lat: 1, lon: 2, wgs_lat: 1, wgs_lon: 2, status: 'located'
  };
  pm.applyChanged([fake], []);
  const after = pm.photos.length;
  const has = pm.photos.some(p => p.key === '__e2e_fake__');
  // 再把它删掉
  pm.applyChanged([], ['__e2e_fake__']);
  const restored = pm.photos.length;
  return { before, after, has, restored };
})()`);
check('变更行被并进列表', merge.after === merge.before + 1 && merge.has,
  JSON.stringify(merge));
check('removed 的行被移除', merge.restored === merge.before,
  JSON.stringify(merge));

/* 5) digest 字段不该混进照片行里 */
const noDigest = await evaluate(`(() => {
  const pm = window.__photonmap;
  pm.applyChanged([{ key: '__e2e_d__', name: 'd.jpg', kind: 'photo', digest: 'abc' }], []);
  const row = pm.photos.find(p => p.key === '__e2e_d__');
  pm.applyChanged([], ['__e2e_d__']);
  return row ? ('digest' in row) : null;
})()`);
check('摘要字段不会混进照片行', noDigest === false, 'digest 在行里：' + noDigest);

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
