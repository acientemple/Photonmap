/* 截取侧栏（设置面板打开）与地图左上角工具列，用于肉眼确认比例。
   用法：node tools/shot_ui.mjs http://127.0.0.1:60426 http://127.0.0.1:9334 /tmp/out */
const BASE = process.argv[2];
const CDP = process.argv[3];
const OUT = process.argv[4] || '/tmp/pm';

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

const created = await send('Target.createTarget', { url: 'about:blank' });
const attached = await send('Target.attachToTarget', { targetId: created.targetId, flatten: true });
const session = attached.sessionId;
await send('Page.enable', {}, session);
await send('Runtime.enable', {}, session);
await send('Emulation.setDeviceMetricsOverride',
  { width: 1280, height: 900, deviceScaleFactor: 2, mobile: false }, session);
await send('Page.navigate', { url: BASE + '/' }, session);
await sleep(5000);

await send('Runtime.evaluate', {
  expression: `(() => {
    const s = document.getElementById('settings');
    s.hidden = false;
    const head = document.getElementById('places-head');
    if (head) head.scrollIntoView({ block: 'start' });
    const side = document.getElementById('side');
    side.scrollTop = side.scrollHeight;
  })()`
}, session);
await sleep(800);
const fs = await import('node:fs');

const side = await send('Page.captureScreenshot',
  { format: 'png', clip: { x: 0, y: 0, width: 300, height: 900, scale: 1 } }, session);
fs.writeFileSync(OUT + '_side.png', Buffer.from(side.data, 'base64'));

/* 地图左上角工具列：在地图页里单独截 */
const created2 = await send('Target.createTarget', { url: BASE + '/map/leaflet' });
const attached2 = await send('Target.attachToTarget', { targetId: created2.targetId, flatten: true });
const session2 = attached2.sessionId;
await send('Page.enable', {}, session2);
await send('Runtime.enable', {}, session2);
await send('Emulation.setDeviceMetricsOverride',
  { width: 900, height: 700, deviceScaleFactor: 2, mobile: false }, session2);
await sleep(4000);
const tools = await send('Page.captureScreenshot',
  { format: 'png', clip: { x: 0, y: 60, width: 200, height: 200, scale: 1 } }, session2);
fs.writeFileSync(OUT + '_tools.png', Buffer.from(tools.data, 'base64'));

console.log('截图写入 ' + OUT + '_side.png / ' + OUT + '_tools.png');
await send('Target.closeTarget', { targetId: created.targetId });
await send('Target.closeTarget', { targetId: created2.targetId });
ws.close();
process.exitCode = 0;
