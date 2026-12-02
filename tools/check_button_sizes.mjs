/* 侧栏与地图工具列的按钮比例检查器。
   起因：设置面板里一条 `#settings button` 的 ID 级规则把地点列表的
   行内小控件全撑成了整行蓝条（展开/收起 253px、删除 253px、移除 229px），
   而它们的正确尺寸是 32px 上下。这脚本守住那条线。

   用法：node tools/check_button_sizes.mjs http://127.0.0.1:8765 http://127.0.0.1:9334
   需要先起一个开了调试端口的无头 Chrome：
     chrome.exe --headless=new --remote-debugging-port=9334 --user-data-dir=<临时目录> */
const BASE = process.argv[2] || 'http://127.0.0.1:8765';
const CDP = process.argv[3] || 'http://127.0.0.1:9334';

/* 上限：这些是「不该超过多少像素」，不是期望值 */
const LIMITS = {
  '.place-act': 64,          /* 移除 / 删除：两个字的行内小控件 */
  '.place-folder-act': 64,
  '.place-toggle': 240,      /* 展开/收起：带文件夹名的标签，按内容宽度收缩 */
  '.pm-tool': 60,            /* 地图左上角工具列：全部同宽同高 */
  '.pm-export-format': 60
};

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
await send('Page.navigate', { url: BASE + '/' }, session);
await sleep(4500);

const expression = `(() => {
  const settings = document.getElementById('settings');
  settings.hidden = false;
  const frame = document.getElementById('mapframe');
  const inner = frame.contentDocument;
  const found = [];
  function scan(root, where) {
    if (!root) return;
    Object.keys(${JSON.stringify(LIMITS)}).forEach(function (sel) {
      root.querySelectorAll(sel).forEach(function (el) {
        const r = el.getBoundingClientRect();
        if (!r.width) return;
        found.push({
          where: where, sel: sel, text: (el.textContent || '').trim().slice(0, 18),
          w: Math.round(r.width), h: Math.round(r.height)
        });
      });
    });
  }
  scan(settings, '设置面板');
  scan(inner, '地图工具列');
  return found;
})()`;

const res = await send('Runtime.evaluate', { expression, returnByValue: true }, session);
const rows = res.result.value || [];
const failures = [];
const seen = new Set();
rows.forEach((row) => {
  const limit = LIMITS[row.sel];
  const key = row.sel + '|' + row.w;
  const line = '  ' + String(row.w).padStart(4) + 'x' + String(row.h).padEnd(4) +
    '  ' + row.where.padEnd(6) + ' ' + row.sel.padEnd(20) + ' 「' + row.text + '」';
  if (!seen.has(key)) { seen.add(key); console.log(line); }
  if (row.w > limit) {
    failures.push(row.where + ' 的 ' + row.sel + '（' + row.text + '）宽 ' +
      row.w + 'px，超过上限 ' + limit + 'px');
  }
});

console.log('');
if (failures.length) {
  console.log('未通过 ' + failures.length + ' 项：');
  failures.slice(0, 8).forEach((f) => console.log('  × ' + f));
  if (failures.length > 8) console.log('  … 其余 ' + (failures.length - 8) + ' 项同类问题');
} else {
  console.log('全部通过：' + rows.length + ' 个控件都在比例范围内');
}

await send('Target.closeTarget', { targetId: created.targetId });
ws.close();
process.exitCode = failures.length ? 1 : 0;
