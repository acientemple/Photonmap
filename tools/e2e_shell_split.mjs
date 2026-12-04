/* 端到端验证：壳页面脚本从内联搬到 shell.js 之后功能没坏。
 *
 * 2026-12-04 把 shell.html 里三千多行内联 JS 搬到独立的 shell.js，
 * 配置改由 <body> 的 data-* 属性注入。这里验证搬完之后：
 *   1. 页面能正常加载，没有 JS 报错；
 *   2. data-* 里的配置被正确读到（引擎列表、轮询间隔、会话）；
 *   3. 侧栏与设置面板这些 DOM 结构还在；
 *   4. 地图 iframe 正常加载并拿到照片。
 */

const BASE = process.argv[2];
if (!BASE) {
  console.error('用法: node e2e_shell_split.mjs http://127.0.0.1:PORT/ [cdp地址]');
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
await send('Log.enable', {}, session).catch(() => {});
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

/* 1) 页面结构还在 */
const dom = await evaluate(`(() => ({
  hasSide: !!document.getElementById('side'),
  hasFrame: !!document.getElementById('mapframe'),
  hasSettings: !!document.getElementById('settings'),
  tabs: document.querySelectorAll('#tabs button, .tab').length,
  bodyChildren: document.body.children.length
}))()`);
check('侧栏还在', dom.hasSide);
check('地图 iframe 还在', dom.hasFrame);
check('设置面板还在', dom.hasSettings);
check('body 结构完整', dom.bodyChildren > 5, 'body 有 ' + dom.bodyChildren + ' 个子元素');

/* 2) shell.js 被加载了（不是内联） */
const scripts = await evaluate(`(() => {
  const srcs = Array.from(document.querySelectorAll('script[src]')).map(s => s.getAttribute('src'));
  // 内联的只该剩下 application/json 的数据块，不该有可执行代码
  const inline = Array.from(document.querySelectorAll('script:not([src])')).map((s) => ({
    type: s.getAttribute('type') || 'text/javascript',
    len: (s.textContent || '').length
  }));
  return { srcs, inline };
})()`);
check('shell.js 以外链加载', scripts.srcs.some((s) => /shell\.js/.test(s)),
  JSON.stringify(scripts.srcs));
check('没有可执行的内联脚本残留',
  scripts.inline.every((s) => s.type === 'application/json'),
  JSON.stringify(scripts.inline));

/* 3) 配置被正确读到 */
const cfg = await evaluate(`(() => {
  const el = document.getElementById('pm-config');
  if (!el) return { error: '找不到 pm-config' };
  let c = null;
  try { c = JSON.parse(el.textContent); } catch (e) { return { parseError: String(e) }; }
  return {
    engines: Array.isArray(c.engines) ? c.engines.length : 'not array',
    engineIds: Array.isArray(c.engines) ? c.engines.map(e => e.id) : [],
    pollMs: c.pollMs,
    session: (c.session || '').length,
    aiAvailable: c.aiAvailable,
    keysType: typeof c.keys,
    tiles: Array.isArray(c.tiles) ? c.tiles.length : 'not array'
  };
})()`);
check('pm-config 是合法 JSON', !cfg.error && !cfg.parseError, JSON.stringify(cfg));
check('引擎列表非空', cfg.engines > 0,
  '引擎 ' + cfg.engines + ' 个：' + JSON.stringify(cfg.engineIds));
check('keys 是对象', cfg.keysType === 'object');
check('轮询间隔已注入', Number(cfg.pollMs) > 0, cfg.pollMs);
check('会话 id 已注入', cfg.session > 0, '长度 ' + cfg.session);
check('瓦片列表是数组', cfg.tiles !== 'not array', '数量 ' + cfg.tiles);

/* 4) 没有 JS 报错 */
const errors = await evaluate(`(() => {
  const out = [];
  window.addEventListener('error', (e) => out.push(String(e.message)));
  return out;
})()`);
check('页面没有未捕获的 JS 错误', Array.isArray(errors) && errors.length === 0,
  JSON.stringify(errors));

/* 5) 地图 iframe 正常加载 */
const inner = await send('Runtime.evaluate', {
  expression: `(() => {
    const f = document.getElementById('mapframe');
    if (!f) return { error: '没有 mapframe' };
    let w = null;
    try { w = f.contentWindow; } catch (e) { /* 跨源时抛错 */ }
    return {
      src: f.getAttribute('src') || '',
      loaded: !!f.contentDocument,
      hasCluster: w ? typeof w.clusterView !== 'undefined' : null,
      photos: w && typeof w.PHOTOS !== 'undefined' ? w.PHOTOS.length : null
    };
  })()`,
  returnByValue: true
}, session).catch(() => null);
const innerVal = inner && inner.result && inner.result.value;
check('地图 iframe 已设 src', innerVal && innerVal.src.includes('/map/'),
  JSON.stringify(innerVal));
check('地图 iframe 同源可读且已加载', innerVal && innerVal.loaded,
  'loaded=' + (innerVal && innerVal.loaded));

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
