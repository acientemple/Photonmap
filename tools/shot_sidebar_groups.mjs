/* 截侧栏头部（靠边按钮）与照片列表（一级折叠块）两处，用于肉眼确认。
 *   用法：node tools/shot_sidebar_groups.mjs <base> <cdp> <out前缀>
 */
const BASE = process.argv[2];
const CDP = process.argv[3];
const OUT = process.argv[4] || '/tmp/pm_groups';

function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.addEventListener('open', () => resolve(ws));
    ws.addEventListener('error', () => reject(new Error('WebSocket 连接失败')));
  });
}
let seq = 0;
const pending = new Map();
const ws = await connect((await fetch(CDP + '/json/version').then((r) => r.json())).webSocketDebuggerUrl);
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? p.reject(new Error(JSON.stringify(msg.error))) : p.resolve(msg.result);
  }
});
function send(method, params, sessionId) {
  seq += 1;
  const id = seq;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    const payload = { id, method, params: params || {} };
    if (sessionId) payload.sessionId = sessionId;
    ws.send(JSON.stringify(payload));
  });
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fs = await import('node:fs');

const created = await send('Target.createTarget', { url: 'about:blank' });
const attached = await send('Target.attachToTarget', { targetId: created.targetId, flatten: true });
const session = attached.sessionId;
await send('Page.enable', {}, session);
await send('Runtime.enable', {}, session);
await send('Emulation.setDeviceMetricsOverride',
  { width: 1280, height: 900, deviceScaleFactor: 2, mobile: false }, session);
await send('Page.navigate', { url: BASE + '/' }, session);
await sleep(5000);

/* 清掉上次留下的展开状态，才能截到「默认收起」的样子 */
await send('Runtime.evaluate', {
  expression: `(() => {
    localStorage.removeItem('photonmap:open-photo-groups');
    localStorage.removeItem('photonmap:open-photo-folders');
  })()`
}, session);
await send('Page.reload', {}, session);
await sleep(5000);

/* 1) 头部：标题 + 靠边按钮 */
const head = await send('Page.captureScreenshot',
  { format: 'png', clip: { x: 0, y: 0, width: 300, height: 120, scale: 1 } }, session);
fs.writeFileSync(OUT + '_head.png', Buffer.from(head.data, 'base64'));

/* 2) 照片列表：一级折叠块收起 / 展开两种状态 */
await send('Runtime.evaluate', {
  expression: `(() => {
    const head = document.getElementById('located-head');
    if (head) head.scrollIntoView({ block: 'start' });
  })()`
}, session);
await sleep(600);
const collapsed = await send('Page.captureScreenshot',
  { format: 'png', clip: { x: 0, y: 0, width: 300, height: 260, scale: 1 } }, session);
fs.writeFileSync(OUT + '_collapsed.png', Buffer.from(collapsed.data, 'base64'));

await send('Runtime.evaluate', {
  expression: `(() => {
    const group = document.querySelector('#list .photo-groups');
    group.open = true;
    group.dispatchEvent(new Event('toggle'));
  })()`
}, session);
await sleep(700);
await send('Runtime.evaluate', {
  expression: `(() => {
    const head = document.getElementById('located-head');
    if (head) head.scrollIntoView({ block: 'start' });
  })()`
}, session);
await sleep(500);
const opened = await send('Page.captureScreenshot',
  { format: 'png', clip: { x: 0, y: 0, width: 300, height: 320, scale: 1 } }, session);
fs.writeFileSync(OUT + '_opened.png', Buffer.from(opened.data, 'base64'));

console.log('截图写入 ' + OUT + '_head.png / _collapsed.png / _opened.png');
await send('Target.closeTarget', { targetId: created.targetId });
ws.close();
process.exitCode = 0;
